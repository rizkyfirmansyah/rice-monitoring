"""Pipeline orchestration service"""
from typing import Dict, List, Optional, Any
from datetime import datetime
from sqlalchemy.orm import Session
import subprocess
import os
import sys
from pathlib import Path
import runpy

from app.database import Job, JobStatus, PipelineExecution
from app.logging_handler import setup_logging
from app.config import settings
from dotenv import load_dotenv


class PipelineOrchestrator:
    """Orchestrates the execution of pipeline steps"""
    
    def __init__(self, db_session: Session):
        self.db_session = db_session
        
    def create_job(self, job_type: str, config: Dict[str, Any]) -> Job:
        """Create a new job record"""
        job = Job(
            job_type=job_type,
            status=JobStatus.PENDING,
            config=config
        )
        self.db_session.add(job)
        self.db_session.commit()
        self.db_session.refresh(job)
        return job

    def _refresh_env(self):
        """Reload .env into process environment so UI changes apply without restart."""
        try:
            load_dotenv(dotenv_path=Path(".env"), override=True)
        except Exception:
            # Non-fatal: container may inject env directly
            pass

    def _run_python_script(self, script_path: Path, argv: List[str], cwd: Path):
        """
        Run a python script as __main__ in-process, but re-runnable (avoids import caching issues).
        """
        original_cwd = os.getcwd()
        original_argv = sys.argv[:]
        try:
            os.chdir(str(cwd))
            sys.argv = argv
            runpy.run_path(str(script_path), run_name="__main__")
        finally:
            sys.argv = original_argv
            os.chdir(original_cwd)

    def _normalize_sentinel_config(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """
        Sentinel toolkit test job expects UPPERCASE keys:
        WORKDIR, BOUNDS, YEARS, MONTHS, COLLECTION, SEARCH_METHOD, OVERLAP
        """
        def pick(*keys, default=None):
            for k in keys:
                if k in config and config.get(k) not in (None, ""):
                    return config.get(k)
            return default

        workdir = pick("WORKDIR", "workdir", default=os.getcwd())
        # Make WORKDIR absolute and container-friendly. If a relative path like "sentinel_downloads"
        # is provided (e.g. from the UI), resolve it under /app/data (or configured base dir).
        if workdir and not Path(str(workdir)).is_absolute():
            base_dir = Path(getattr(settings, "DATA_BASE_DIR", None) or getattr(settings, "BALI_BASE_DIR", None) or "/app/data")
            workdir = str((base_dir / str(workdir)).resolve())
        else:
            workdir = str(Path(str(workdir)).resolve())
        bounds = pick("BOUNDS", "bounds")
        years = pick("YEARS", "years")
        months = pick("MONTHS", "months")
        collection = pick("COLLECTION", "collection", "colletion")  # tolerate older typo
        search_method = pick("SEARCH_METHOD", "search_method", default="intersect")
        overlap = pick("OVERLAP", "overlap", default=25.0)

        normalized = dict(config)
        normalized.update(
            {
                "WORKDIR": workdir,
                "BOUNDS": bounds,
                "YEARS": years,
                "MONTHS": months,
                "COLLECTION": collection,
                "SEARCH_METHOD": search_method,
                "OVERLAP": overlap,
                # Also provide lowercase for our own code paths
                "workdir": workdir,
                "bounds": bounds,
                "years": years,
                "months": months,
                "collection": collection,
                "search_method": search_method,
                "overlap": overlap,
            }
        )
        return normalized
    
    def execute_sentinel_download(self, job: Job, config: Dict[str, Any]):
        """Execute Sentinel data download and processing"""
        self._refresh_env()
        job.status = JobStatus.RUNNING
        job.started_at = datetime.utcnow()
        self.db_session.commit()
        
        std_logger = None
        loguru_logger = None
        
        try:
            # Setup logging with job context
            std_logger, loguru_logger = setup_logging(
                self.db_session, 
                "sentinel_toolkit",
                job.id,
                settings.LOG_LEVEL
            )
            
            # Add sentinel toolkit to path
            sentinel_path = Path(settings.SENTINEL_TOOLKIT_PATH)
            if not sentinel_path.exists():
                raise FileNotFoundError(f"Sentinel toolkit path not found: {sentinel_path}")
            
            sys.path.insert(0, str(sentinel_path))
            
            # Check if this is an HLS collection
            collection = config.get("COLLECTION") or config.get("collection", "s1")
            is_hls = collection.upper() in ["HLSS30", "HLSL30", "ECO_L2T_STARS"]
            
            # Prepare config file
            import yaml
            import tempfile
            
            # Set working directory if specified
            workdir = config.get("WORKDIR") or config.get("workdir", os.getcwd())
            # If workdir is relative (e.g. "sentinel_downloads"), resolve it under the data base dir
            # so subprocess(cwd=...) always points to a real path inside the container.
            if workdir and not os.path.isabs(str(workdir)):
                base_dir = Path(getattr(settings, "DATA_BASE_DIR", None) or getattr(settings, "BALI_BASE_DIR", None) or "/app/data")
                workdir = str((base_dir / str(workdir)).resolve())
            # Convert to absolute path for subprocess (no-op if already absolute)
            workdir = os.path.abspath(str(workdir))
            os.makedirs(workdir, exist_ok=True)
            original_cwd = os.getcwd()
            config_path = None
            
            try:
                os.chdir(workdir)
                
                if is_hls:
                    # HLS download: use in-app earthaccess-based downloader to avoid any dependency
                    # on external sentinel_toolkit "tests" scripts (which may not be present/mounted).
                    # Normalize HLS config
                    bounds = config.get("BOUNDS") or config.get("bounds")
                    if not bounds:
                        raise ValueError("BOUNDS must be provided for HLS downloads")
                    
                    # HLS config needs TIME_BOUNDS, OUTDIR, BOUNDS, COLLECTION
                    #
                    # IMPORTANT (requested): keep ALL downloaded imagery collections under ONE directory
                    # so downstream steps can scan a single canonical location.
                    # Canonical: /app/data/sentinel_downloads/hls
                    outdir_base = Path(settings.SENTINEL_DOWNLOADS_DIR) / "hls"
                    outdir = os.path.abspath(str(outdir_base))
                    os.makedirs(outdir, exist_ok=True)
                    
                    hls_config = {
                        "WORKDIR": workdir,
                        "OUTDIR": outdir,
                        "BOUNDS": bounds,
                        "COLLECTION": collection,
                    }
                    
                    # If TIME_BOUNDS not provided, construct from YEARS/MONTHS
                    time_bounds = config.get("TIME_BOUNDS") or config.get("time_bounds")
                    if not time_bounds:
                        years = config.get("YEARS") or config.get("years")
                        months = config.get("MONTHS") or config.get("months")
                        if years and months:
                            if isinstance(years, (int, str)):
                                years = [int(years)]
                            elif isinstance(years, list):
                                years = [int(y) for y in years]
                            else:
                                years = [2024]
                            
                            if isinstance(months, (int, str)):
                                months = [int(months)]
                            elif isinstance(months, list):
                                months = [int(m) for m in months]
                            else:
                                months = list(range(1, 13))
                            
                            # Use first year/month for start, last year/month for end
                            start_date = datetime(int(years[0]), int(months[0]), 1)
                            # Get last month, assume 28 days for safety
                            end_month = int(months[-1])
                            end_year = int(years[-1])
                            # Handle year rollover if needed
                            if len(months) > 1 and months[-1] < months[0]:
                                end_year = int(years[-1]) if len(years) > 1 else int(years[0])
                            
                            end_date = datetime(end_year, end_month, 28)
                            hls_config["TIME_BOUNDS"] = [
                                start_date.strftime("%Y-%m-%d %H:%M:%S"),
                                end_date.strftime("%Y-%m-%d %H:%M:%S")
                            ]
                        else:
                            raise ValueError("Either TIME_BOUNDS or YEARS/MONTHS must be provided for HLS downloads")
                    else:
                        # Ensure TIME_BOUNDS is a list of two datetime strings
                        if isinstance(time_bounds, list) and len(time_bounds) == 2:
                            hls_config["TIME_BOUNDS"] = time_bounds
                        else:
                            raise ValueError(f"TIME_BOUNDS must be a list of two datetime strings, got: {time_bounds}")
                    
                    # Log the config for debugging
                    loguru_logger.info(f"HLS config to be written: {hls_config}")
                    
                    with tempfile.NamedTemporaryFile(mode='w', suffix='.yml', delete=False) as f:
                        yaml.dump(hls_config, f, default_flow_style=False)
                        config_path = f.name
                    
                    # Verify config file was created and is readable
                    if not Path(config_path).exists():
                        raise FileNotFoundError(f"Failed to create config file: {config_path}")
                    loguru_logger.info(f"Created HLS config file: {config_path}")
                    
                    # Verify .netrc authentication file exists (HLS uses earthaccess)
                    netrc_path = Path.home() / ".netrc"
                    if not netrc_path.exists():
                        loguru_logger.warning(f".netrc file not found at {netrc_path}. HLS downloads require NASA Earthdata authentication.")
                        loguru_logger.warning("Ensure .netrc is mounted in Docker container at /root/.netrc with NASA Earthdata credentials")
                    else:
                        try:
                            from netrc import netrc
                            rc_file = netrc()
                            if "urs.earthdata.nasa.gov" not in rc_file.hosts:
                                loguru_logger.warning(".netrc missing entry for urs.earthdata.nasa.gov (required for HLS downloads)")
                            else:
                                loguru_logger.info(".netrc authentication file verified - contains NASA Earthdata credentials")
                        except Exception as e:
                            loguru_logger.warning(f"Could not verify .netrc file: {e}")
                    
                    # Execute HLS download(s)
                    std_logger.info(f"Starting HLS download job {job.id}")
                    std_logger.info(f"Collection: {collection}")
                    std_logger.info(f"Config: {hls_config}")

                    from app.services.hls_download import download_hls

                    # Allow downloading "all HLS collections" in one job.
                    # - If COLLECTION is HLSS30 or HLSL30 -> single.
                    # - If COLLECTION is "HLS" / "HLS_ALL" / "ALL" -> both S30+L30.
                    # - If COLLECTION is a list -> download each.
                    col_raw = config.get("COLLECTION") or config.get("collection", "HLSS30")
                    if isinstance(col_raw, (list, tuple)):
                        collections_to_download = [str(c).upper() for c in col_raw]
                    else:
                        col_norm = str(col_raw).upper()
                        if col_norm in ("HLS", "HLS_ALL", "ALL", "HLSBOTH", "HLS_BOTH"):
                            collections_to_download = ["HLSS30", "HLSL30"]
                        else:
                            collections_to_download = [col_norm]

                    results_by_collection = {}
                    all_downloaded_files = []
                    total_granules_found = 0
                    total_files_downloaded = 0

                    for col in collections_to_download:
                        res = download_hls(
                            bounds=hls_config["BOUNDS"],
                            time_bounds=hls_config.get("TIME_BOUNDS"),
                            collection=str(col).upper(),
                            outdir=hls_config["OUTDIR"],
                            logger=loguru_logger,
                        )
                        results_by_collection[col] = {
                            "outdir": res.outdir,
                            "time_bounds": list(res.time_bounds),
                            "bbox": list(res.bbox),
                            "granules_found": res.granules_found,
                            "files_downloaded": res.files_downloaded,
                            "downloaded_files": list(res.downloaded_files),
                        }
                        all_downloaded_files.extend(list(res.downloaded_files))
                        total_granules_found += int(res.granules_found or 0)
                        total_files_downloaded += int(res.files_downloaded or 0)
                    
                    loguru_logger.info(f"Completed HLS download job {job.id}")
                    job.status = JobStatus.COMPLETED
                    job.completed_at = datetime.utcnow()
                    job.job_metadata = {
                        "collection": collection,
                        "collections": collections_to_download,
                        "type": "hls",
                        # Canonical outdir for all HLS downloads
                        "outdir": outdir,
                        "results_by_collection": results_by_collection,
                        "granules_found": total_granules_found,
                        "files_downloaded": total_files_downloaded,
                        # Persist full list for traceability/auditing (requested).
                        "downloaded_files": all_downloaded_files,
                    }
                    
                else:
                    # Original Sentinel-1/2/Landsat logic
                    config = self._normalize_sentinel_config(config)
                    
                    with tempfile.NamedTemporaryFile(mode='w', suffix='.yml', delete=False) as f:
                        yaml.dump(config, f)
                        config_path = f.name
                    
                    # Verify .netrc authentication file exists
                    netrc_path = Path.home() / ".netrc"
                    if not netrc_path.exists():
                        loguru_logger.warning(f".netrc file not found at {netrc_path}. Sentinel downloads may fail without authentication.")
                        loguru_logger.warning("Ensure .netrc is mounted in Docker container at /root/.netrc")
                    else:
                        # Verify .netrc can be read and contains required hosts
                        try:
                            from netrc import netrc
                            rc_file = netrc()
                            required_hosts = ["catalogue.copernicus.gov.au", "urs.earthdata.nasa.gov"]
                            missing_hosts = []
                            for host in required_hosts:
                                if host not in rc_file.hosts:
                                    missing_hosts.append(host)
                            if missing_hosts:
                                loguru_logger.warning(f".netrc missing entries for: {missing_hosts}")
                            else:
                                loguru_logger.info(".netrc authentication file verified - contains required hosts")
                        except Exception as e:
                            loguru_logger.warning(f"Could not verify .netrc file: {e}")
                    
                    # Execute
                    std_logger.info(f"Starting Sentinel download job {job.id}")
                    std_logger.info(f"Config: {config}")
                    
                    # Run the job using subprocess to avoid Click invocation issues
                    script_path = sentinel_path / "tests" / "test_sentinel_collection.py"
                    option_value = config.get("option", "fetch")
                    abs_config_path = str(Path(config_path).absolute())
                    abs_toolkit_root = str(sentinel_path.absolute())
                    abs_workdir = str(Path(workdir).absolute())
                    # Verify paths exist (script file check is still useful even when running -m)
                    if not script_path.exists():
                        raise FileNotFoundError(
                            f"Sentinel toolkit entrypoint not found: {script_path}. "
                            f"Your SENTINEL_TOOLKIT_PATH is {sentinel_path}. "
                            "Please mount/copy the sentinel_toolkit (with tests/test_sentinel_collection.py) into the container "
                            "or set SENTINEL_TOOLKIT_PATH accordingly."
                        )
                    if not Path(abs_config_path).exists():
                        raise FileNotFoundError(f"Config file not found: {abs_config_path}")
                    if not Path(abs_workdir).exists():
                        raise FileNotFoundError(f"Working directory not found: {abs_workdir}")
                    # Verify sys.executable exists
                    if not Path(sys.executable).exists():
                        raise FileNotFoundError(f"Python executable not found: {sys.executable}")
                    # Ensure the subprocess can import `tests.*` from the toolkit
                    env = dict(os.environ)
                    env["PYTHONPATH"] = abs_toolkit_root + os.pathsep + env.get("PYTHONPATH", "")
                    # Log the command for debugging
                    cmd = [sys.executable, "-m", "tests.test_sentinel_collection", "--config", abs_config_path, "--option", option_value]
                    std_logger.info(f"Executing command: {' '.join(cmd)}")
                    std_logger.info(f"Toolkit root (cwd): {abs_toolkit_root}")
                    std_logger.info(f"Workdir: {abs_workdir}")
                    result = subprocess.run(cmd, cwd=abs_toolkit_root, env=env, capture_output=True, text=True, check=False)
                    if result.stdout:
                        loguru_logger.info(f"Sentinel download stdout: {result.stdout}")
                    if result.stderr:
                        loguru_logger.error(f"Sentinel download stderr: {result.stderr}")
                    if result.returncode != 0:
                        raise RuntimeError(f"Sentinel download failed with exit code {result.returncode}: {result.stderr or result.stdout}")
                    
                    # Verify all images have been downloaded before marking as completed
                    loguru_logger.info("Verifying downloaded images...")
                    verification_result = self._verify_sentinel_downloads(config, workdir, loguru_logger)
                    
                    # Only mark as completed if verification passes and we have processed files
                    if not verification_result["success"]:
                        error_msg = verification_result.get("error", "Verification failed")
                        loguru_logger.error(f"Download verification failed: {error_msg}")
                        loguru_logger.error(f"Verification details: {verification_result.get('summary', 'N/A')}")
                        
                        # If strict mode (no files at all), fail the job
                        if verification_result.get("strict", False):
                            raise Exception(f"Download verification failed: {error_msg}. Details: {verification_result.get('summary', 'N/A')}")
                        else:
                            # Some files missing but we have some - log warning but continue
                            loguru_logger.warning(f"Some files may be missing, but proceeding with available files")
                    
                    # Double-check: Only mark as completed if we have processed files
                    processed_count = verification_result.get("processed_count", 0)
                    if processed_count == 0:
                        raise Exception("No processed images found. Cannot proceed to next step. Please check download logs.")
                    
                    job.status = JobStatus.COMPLETED
                    job.completed_at = datetime.utcnow()
                    job.job_metadata = {
                        "config_file": config_path,
                        "verification": verification_result
                    }
                    loguru_logger.info(f"Completed Sentinel download job {job.id}")
                    loguru_logger.info(f"Verification passed: {verification_result.get('summary', 'N/A')}")
                    loguru_logger.info(f"Processed files count: {processed_count}")
                
            finally:
                os.chdir(original_cwd)
                # Clean up temp config file
                if config_path and os.path.exists(config_path):
                    try:
                        os.remove(config_path)
                    except Exception:
                        pass
            
        except Exception as e:
            job.status = JobStatus.FAILED
            job.error_message = str(e)
            job.completed_at = datetime.utcnow()
            if std_logger:
                std_logger.error(f"Failed Sentinel download job {job.id}: {e}", exc_info=True)
            else:
                print(f"Failed Sentinel download job {job.id}: {e}")
        finally:
            self.db_session.commit()
    
    def _verify_sentinel_downloads(self, config: Dict[str, Any], workdir: str, logger) -> Dict[str, Any]:
        """
        Verify that all expected Sentinel images have been downloaded and processed.
        
        Args:
            config: Sentinel download configuration
            workdir: Working directory where downloads are stored
            logger: Logger instance
            
        Returns:
            Dictionary with verification results:
            {
                "success": bool,
                "summary": str,
                "expected_count": int,
                "downloaded_count": int,
                "processed_count": int,
                "missing_files": List[str],
                "error": str (if failed)
            }
        """
        try:
            years = config.get("YEARS") or config.get("years") or []
            months = config.get("MONTHS") or config.get("months") or []
            collection = config.get("COLLECTION") or config.get("collection", "s1")
            
            workdir_path = Path(workdir)
            total_expected = 0
            total_downloaded = 0
            total_processed = 0
            missing_files = []
            
            # Check job summary files to get expected counts
            for year in years:
                job_summary_file = workdir_path / f"job_summary_{year}.csv"
                expected_for_year = 0
                downloaded_for_year = 0
                processed_for_year = 0
                
                if job_summary_file.exists():
                    import pandas as pd
                    try:
                        df = pd.read_csv(job_summary_file)
                        expected_for_year = len(df)
                        total_expected += expected_for_year
                        
                        # Count downloaded files (check for .zip or .tif files)
                        for _, row in df.iterrows():
                            filename = row.get("filename", "")
                            if not filename:
                                continue
                            
                            # Check for processed .tif file
                            tif_filename = filename.replace(".zip", ".tif")
                            year_dir = workdir_path / str(year)
                            
                            if (year_dir / tif_filename).exists():
                                processed_for_year += 1
                                total_processed += 1
                            elif (year_dir / filename).exists():
                                downloaded_for_year += 1
                                total_downloaded += 1
                            else:
                                missing_files.append(f"{year}/{filename}")
                    except Exception as e:
                        logger.warning(f"Error reading job_summary_{year}.csv: {e}")
                
                # Also check directory directly for .tif files
                year_dir = workdir_path / str(year)
                if year_dir.exists():
                    tif_files = list(year_dir.glob("*.tif"))
                    processed_count = len(tif_files)
                    if processed_count > processed_for_year:
                        processed_for_year = processed_count
                        total_processed = max(total_processed, processed_for_year)
                
                logger.info(f"Year {year}: Expected={expected_for_year}, Downloaded={downloaded_for_year}, Processed={processed_for_year}")
            
            # Re-count processed files directly from directories (most reliable)
            # This ensures we have accurate count regardless of job_summary file
            total_processed = 0
            for year in years:
                year_dir = workdir_path / str(year)
                if year_dir.exists():
                    tif_files = list(year_dir.glob("*.tif"))
                    total_processed += len(tif_files)
                    logger.info(f"Year {year} directory: Found {len(tif_files)} .tif files")
            
            # Determine success criteria
            # STRICT: Only mark as completed if processed files exist
            success = True
            summary_parts = []
            
            if total_processed == 0:
                # No processed files found - this is a failure
                success = False
                summary_parts.append("No processed images (.tif files) found in output directory")
                result = {
                    "success": False,
                    "summary": "; ".join(summary_parts),
                    "expected_count": total_expected,
                    "downloaded_count": total_downloaded,
                    "processed_count": 0,
                    "missing_files": missing_files[:10],
                    "error": "No processed images found in output directory",
                    "strict": True  # Fail the job - no files at all
                }
                return result
            
            # We have some processed files
            if total_expected > 0:
                # We have expected count from job summary
                if total_processed < total_expected:
                    # Some files missing, but we have some - warn but don't fail
                    success = True  # Still mark as completed if we have files
                    summary_parts.append(f"Processed {total_processed}/{total_expected} expected files")
                    logger.warning(f"Some files may be missing: {total_processed}/{total_expected} processed")
                else:
                    summary_parts.append(f"All {total_processed} expected files processed")
            else:
                # No job summary, but we found files - that's good
                summary_parts.append(f"Found {total_processed} processed files")
            
            summary = "; ".join(summary_parts) if summary_parts else f"Found {total_processed} processed files"
            
            result = {
                "success": True,  # Always True if we have processed files
                "summary": summary,
                "expected_count": total_expected,
                "downloaded_count": total_downloaded,
                "processed_count": total_processed,
                "missing_files": missing_files[:10] if missing_files else [],
            }
            
            return result
            
        except Exception as e:
            logger.error(f"Error during download verification: {e}", exc_info=True)
            return {
                "success": False,
                "summary": f"Verification error: {str(e)}",
                "error": str(e),
                "expected_count": 0,
                "downloaded_count": 0,
                "processed_count": 0,
                "missing_files": [],
                "strict": False  # Don't fail job on verification error
            }
    
    def execute_rice_training(self, job: Job, config: Dict[str, Any]):
        """Execute rice mapper training"""
        self._refresh_env()
        job.status = JobStatus.RUNNING
        job.started_at = datetime.utcnow()
        self.db_session.commit()
        
        std_logger = None
        loguru_logger = None
        
        try:
            std_logger, loguru_logger = setup_logging(
                self.db_session,
                "rice_mapper",
                job.id,
                settings.LOG_LEVEL
            )
            
            # Add rice mapper to path
            rice_path = Path(settings.RICE_MAPPER_PATH)
            if not rice_path.exists():
                raise FileNotFoundError(f"Rice mapper path not found: {rice_path}")
            
            sys.path.insert(0, str(rice_path))
            
            # Set environment variables
            env_vars = config.get("env", {})
            for key, value in env_vars.items():
                os.environ[key] = str(value)
            
            # Import and run training
            loguru_logger.info(f"Starting rice training job {job.id}")
            
            # Change to rice mapper directory
            original_cwd = os.getcwd()
            try:
                os.chdir(rice_path)
                
                aoi = config.get("aoi", "Tabanan")
                # Handle aoi as list (from multiselect) or string
                if isinstance(aoi, list):
                    aoi = ",".join(aoi) if aoi else "Tabanan"
                elif not aoi:
                    aoi = "Tabanan"
                try:
                    script_path = rice_path / "main_ML.py"
                    self._run_python_script(
                        script_path=script_path,
                        argv=["main_ML.py", "--aoi", aoi],
                        cwd=rice_path
                    )
                    
                    job.status = JobStatus.COMPLETED
                    job.completed_at = datetime.utcnow()
                    loguru_logger.info(f"Completed rice training job {job.id}")
                finally:
                    pass
                
            finally:
                os.chdir(original_cwd)
            
        except Exception as e:
            job.status = JobStatus.FAILED
            job.error_message = str(e)
            job.completed_at = datetime.utcnow()
            if loguru_logger:
                loguru_logger.error(f"Failed rice training job {job.id}: {e}")
            else:
                print(f"Failed rice training job {job.id}: {e}")
        finally:
            self.db_session.commit()
    
    def execute_rice_inference(self, job: Job, config: Dict[str, Any]):
        """Execute rice mapper inference"""
        self._refresh_env()
        job.status = JobStatus.RUNNING
        job.started_at = datetime.utcnow()
        self.db_session.commit()
        
        std_logger = None
        loguru_logger = None
        
        try:
            std_logger, loguru_logger = setup_logging(
                self.db_session,
                "rice_mapper",
                job.id,
                settings.LOG_LEVEL
            )
            
            # Add rice mapper to path
            rice_path = Path(settings.RICE_MAPPER_PATH)
            if not rice_path.exists():
                raise FileNotFoundError(f"Rice mapper path not found: {rice_path}")
            
            sys.path.insert(0, str(rice_path))
            
            # Set environment variables
            env_vars = config.get("env", {})
            for key, value in env_vars.items():
                os.environ[key] = str(value)
            
            # Execute inference steps
            steps = config.get("steps", [])
            original_cwd = os.getcwd()
            
            try:
                os.chdir(rice_path)
                
                for step in steps:
                    step_name = step.get("name", "unknown")
                    step_type = step.get("type", "unknown")
                    step_config = step.get("config", {})
                    loguru_logger.info(f"Executing inference step: {step_name} (type: {step_type})")
                    
                    try:
                        # Execute step based on type
                        if step_type == "timeseries":
                            # run_timeseries_slices.py uses --index argument
                            index = step_config.get("index", 0)
                            aoi = step_config.get("aoi", env_vars.get("BALI_AOI_NAMES", "Tabanan"))
                            # Handle aoi as list (from multiselect), comma-separated string, or single string
                            if isinstance(aoi, list):
                                aoi_list = aoi if aoi else ["Tabanan"]
                            elif isinstance(aoi, str) and "," in aoi:
                                aoi_list = [a.strip() for a in aoi.split(",")]
                            else:
                                aoi_list = [aoi] if aoi else ["Tabanan"]
                            
                            for aoi_item in aoi_list:
                                loguru_logger.info(f"Processing AOI: {aoi_item}")
                                script_path = rice_path / "run_timeseries_slices.py"
                                self._run_python_script(
                                    script_path=script_path,
                                    argv=["run_timeseries_slices.py", "--aoi", aoi_item, "--index", str(index)],
                                    cwd=rice_path
                                )
                            
                        elif step_type == "inference":
                            # run_inference_slice.py uses --index argument
                            index = step_config.get("index", 0)
                            aoi = step_config.get("aoi", env_vars.get("BALI_AOI_NAMES", "Tabanan"))
                            # Handle aoi as list (from multiselect), comma-separated string, or single string
                            if isinstance(aoi, list):
                                aoi_list = aoi if aoi else ["Tabanan"]
                            elif isinstance(aoi, str) and "," in aoi:
                                aoi_list = [a.strip() for a in aoi.split(",")]
                            else:
                                aoi_list = [aoi] if aoi else ["Tabanan"]
                            
                            for aoi_item in aoi_list:
                                loguru_logger.info(f"Processing AOI: {aoi_item}")
                                script_path = rice_path / "run_inference_slice.py"
                                self._run_python_script(
                                    script_path=script_path,
                                    argv=["run_inference_slice.py", "--aoi", aoi_item, "--index", str(index)],
                                    cwd=rice_path
                                )
                            
                        elif step_type == "merge":
                            # merge_inference_to_tif.py may have arguments
                            script_path = rice_path / "merge_inference_to_tif.py"
                            self._run_python_script(
                                script_path=script_path,
                                argv=["merge_inference_to_tif.py"] + step_config.get("args", []),
                                cwd=rice_path
                            )
                            
                        elif step_type == "ndvi":
                            # main_ndvi.py has main(training, inference) function
                            training = step_config.get("training", False)
                            inference = step_config.get("inference", True)
                            from main_ndvi import main as ndvi_main
                            ndvi_main(training, inference)
                            
                        elif step_type == "lswi":
                            # main_lswi.py has main(training, inference) function
                            training = step_config.get("training", False)
                            inference = step_config.get("inference", True)
                            from main_lswi import main as lswi_main
                            lswi_main(training, inference)
                            
                        elif step_type == "dem":
                            # main_DEM.py has main(training, inference) function
                            training = step_config.get("training", False)
                            inference = step_config.get("inference", True)
                            from main_DEM import main as dem_main
                            dem_main(training, inference)
                            
                        else:
                            loguru_logger.warning(f"Unknown step type: {step_type}")
                    finally:
                        pass
                
                job.status = JobStatus.COMPLETED
                job.completed_at = datetime.utcnow()
                job.job_metadata = {"steps_executed": [s.get("name") for s in steps]}
                loguru_logger.info(f"Completed rice inference job {job.id}")
                
            finally:
                os.chdir(original_cwd)
            
        except Exception as e:
            job.status = JobStatus.FAILED
            job.error_message = str(e)
            job.completed_at = datetime.utcnow()
            if loguru_logger:
                loguru_logger.error(f"Failed rice inference job {job.id}: {e}")
            else:
                print(f"Failed rice inference job {job.id}: {e}")
        finally:
            self.db_session.commit()
    
    def execute_rs_preprocessing(self, job: Job, config: Dict[str, Any]):
        """Execute remote sensing preprocessing (mosaicking, indices, merging)"""
        self._refresh_env()
        job.status = JobStatus.RUNNING
        job.started_at = datetime.utcnow()
        self.db_session.commit()
        
        std_logger = None
        loguru_logger = None
        
        try:
            std_logger, loguru_logger = setup_logging(
                self.db_session,
                "rs_preprocessing",
                job.id,
                settings.LOG_LEVEL
            )
            
            # Add RS mapper to path
            rs_path = Path(settings.RS_MAPPER_PATH)
            if not rs_path.exists():
                raise FileNotFoundError(f"RS mapper path not found: {rs_path}")
            
            # CRITICAL: Disable OpenCL BEFORE adding to sys.path or importing anything
            # This must happen before any GeoStack/GDAL/OpenCV imports to prevent OpenCL initialization errors
            
            # Always disable OpenCV OpenCL first (prevents "Cannot initialise OpenCL" errors)
            os.environ.setdefault("OPENCV_OPENCL_RUNTIME", "disabled")
            os.environ.setdefault("OPENCV_OPENCL_DEVICE", "disabled")
            
            # Disable GDAL/GeoStack OpenCL unless explicitly enabled
            if "CPL_OPENCL" not in os.environ or os.environ.get("CPL_OPENCL", "").upper() == "NO":
                enable_gpu = os.environ.get("ENABLE_GPU", "0").upper() in ("1", "YES", "TRUE")
                if not enable_gpu:
                    # Disable OpenCL to prevent initialization errors
                    os.environ["CPL_OPENCL"] = "NO"
                    os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
                    # Additional OpenCL disable flags for GeoStack
                    os.environ.setdefault("OPENCL_DEVICE", "OFF")
                    os.environ.setdefault("OPENCL_DRIVER", "OFF")
            
            sys.path.insert(0, str(rs_path))
            
            # Set environment variables
            env_vars = config.get("env", {})
            for key, value in env_vars.items():
                os.environ[key] = str(value)
            
            # Ensure OpenCL is still disabled after setting env vars (in case env vars override it)
            # Re-check and enforce OpenCV OpenCL disable
            os.environ.setdefault("OPENCV_OPENCL_RUNTIME", "disabled")
            os.environ.setdefault("OPENCV_OPENCL_DEVICE", "disabled")
            
            if os.environ.get("CPL_OPENCL", "").upper() != "NO":
                enable_gpu = os.environ.get("ENABLE_GPU", "0").upper() in ("1", "YES", "TRUE")
                if not enable_gpu:
                    os.environ["CPL_OPENCL"] = "NO"
                    os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
                    os.environ.setdefault("OPENCL_DEVICE", "OFF")
                    os.environ.setdefault("OPENCL_DRIVER", "OFF")
            
            loguru_logger.info(f"Starting RS preprocessing job {job.id}")
            
            # Change to RS mapper directory
            original_cwd = os.getcwd()
            try:
                os.chdir(rs_path)
                
                # Get preprocessing steps from config
                steps = config.get("steps", ["mosaic", "indices", "merge"])
                year = config.get("year", 2024)
                sensor = config.get("sensor", "sentinel30")  # or "landsat30"
                workdir = config.get("workdir", str(Path(settings.BALI_BASE_DIR)))
                frequency = config.get("frequency", 30)
                overlap = config.get("overlap", False)
                index = config.get("index", "NDVI")
                
                # Set workdir environment if provided
                if workdir:
                    # Normalize workdir: config sometimes uses "data" (relative), but inside the
                    # container the canonical data volume is settings.BALI_BASE_DIR (/app/data).
                    w = str(workdir).strip()
                    if w in ("data", "./data"):
                        w = str(Path(settings.BALI_BASE_DIR))
                    elif not Path(w).is_absolute():
                        # Interpret other relative paths as relative to /app (container WORKDIR)
                        w = str((Path("/app") / w).resolve())
                    os.environ["workdir"] = w
                    workdir = w

                # -----------------------------------------------------------------
                # HLS input staging:
                # Ensure RS preprocessing scans `/app/data/sentinel_downloads/hls`
                # and builds the directory structure expected by the mosaicker:
                #   /app/data/S30/<YYYYDDD>/*.tif
                #   /app/data/L30/<YYYYDDD>/*.tif
                # Source layout (from downloader):
                #   /app/data/sentinel_downloads/hls/<year>/*.tif
                # -----------------------------------------------------------------
                def _stage_hls_inputs(hls_root: Path, out_root: Path, data_year: int) -> Dict[str, Any]:
                    src_year_dir = hls_root / str(data_year)
                    staged = 0
                    skipped = 0
                    errors: List[str] = []
                    by_sensor: Dict[str, int] = {}
                    date_doys: set[str] = set()

                    if not src_year_dir.exists():
                        return {
                            "source_dir": str(src_year_dir),
                            "exists": False,
                            "staged_files": 0,
                            "skipped_files": 0,
                            "by_sensor": {},
                            "date_doys": [],
                            "errors": [],
                        }

                    for f in sorted(src_year_dir.glob("*.tif")):
                        name = f.name
                        parts = name.split(".")
                        # Expected: HLS.<S30|L30>.<tile>.<YYYYDDDThhmmss>.v2.0.<band>.tif
                        if len(parts) < 7:
                            skipped += 1
                            continue
                        sensor_code = parts[1].upper()
                        date_part = parts[3]
                        if len(date_part) < 7:
                            skipped += 1
                            continue
                        date_doy = date_part[:7]
                        if sensor_code not in ("S30", "L30"):
                            skipped += 1
                            continue

                        dest_dir = out_root / sensor_code / date_doy
                        dest_dir.mkdir(parents=True, exist_ok=True)
                        dest_path = dest_dir / name
                        if dest_path.exists():
                            skipped += 1
                            continue
                        try:
                            # Prefer symlink to avoid extra disk usage.
                            os.symlink(str(f), str(dest_path))
                            staged += 1
                            by_sensor[sensor_code] = by_sensor.get(sensor_code, 0) + 1
                            date_doys.add(date_doy)
                        except Exception as e:
                            # Fallback to copying if filesystem doesn't support symlinks.
                            try:
                                import shutil
                                shutil.copy2(str(f), str(dest_path))
                                staged += 1
                                by_sensor[sensor_code] = by_sensor.get(sensor_code, 0) + 1
                                date_doys.add(date_doy)
                            except Exception as e2:
                                errors.append(f"{name}: symlink_err={e} copy_err={e2}")

                    return {
                        "source_dir": str(src_year_dir),
                        "exists": True,
                        "staged_files": staged,
                        "skipped_files": skipped,
                        "by_sensor": by_sensor,
                        "date_doys_count": len(date_doys),
                        "date_doys_sample": sorted(list(date_doys))[:10],
                        "errors_sample": errors[:10],
                    }

                # Always stage from /app/data/sentinel_downloads/hls (requested by user)
                hls_root = Path(settings.SENTINEL_DOWNLOADS_DIR) / "hls"
                stage_info = _stage_hls_inputs(hls_root=hls_root, out_root=Path(workdir), data_year=int(year))
                loguru_logger.info(f"HLS staging: {stage_info}")
                
                loguru_logger.info(f"Preprocessing config: year={year}, sensor={sensor}, workdir={workdir}")
                
                # Step 1: Mosaicking
                if "mosaic" in steps:
                    loguru_logger.info("Step 1: Running mosaicking...")
                    # Run mosaicking script
                    import subprocess
                    mosaic_script = rs_path / "run_mosaicer.sh"
                    if mosaic_script.exists():
                        # Run both sensors by default (merge step expects both when available)
                        sensors = config.get("sensors") or [sensor]
                        if isinstance(sensors, str):
                            sensors = [sensors]
                        # If user configured "sentinel30" only, still try landsat30 if HLS provides it.
                        if "landsat30" not in [str(s).lower() for s in sensors]:
                            sensors = list(sensors) + ["landsat30"]

                        for s in sensors:
                            result = subprocess.run(
                                ["bash", str(mosaic_script), str(s), str(year)],
                            cwd=str(rs_path),
                            capture_output=True,
                                text=True,
                                env=dict(os.environ, DATA_DIR=str(workdir), BALI_BASE_DIR=str(workdir)),
                            )
                            if result.returncode != 0:
                                raise RuntimeError(f"Mosaicking failed ({s}): {result.stderr or result.stdout}")
                            loguru_logger.info(f"Mosaicking completed ({s})")
                    else:
                        # Fallback: run Python script directly
                        loguru_logger.info("Running Python mosaicking...")
                        from mosaic_L30_job import main as mosaic_main
                        # This would need date_doy and band parameters
                        # For now, log that manual configuration is needed
                        loguru_logger.warning("Python mosaicking requires date_doy and band parameters")
                
                # Step 2: Compute indices (NDVI, LSWI)
                if "indices" in steps:
                    loguru_logger.info("Step 2: Computing indices...")
                    import subprocess
                    
                    # Compute NDVI
                    ndvi_script = rs_path / "compute_ndvi.sh"
                    if ndvi_script.exists():
                        result = subprocess.run(
                            ["bash", str(ndvi_script), str(year)],
                            cwd=str(rs_path),
                            capture_output=True,
                            text=True,
                            env=dict(os.environ, DATA_DIR=str(workdir), BALI_BASE_DIR=str(workdir)),
                        )
                        if result.returncode != 0:
                            loguru_logger.warning(f"NDVI computation warning: {result.stderr}")
                        else:
                            loguru_logger.info("NDVI computation completed")
                    
                    # Compute LSWI
                    lswi_script = rs_path / "compute_lswi.sh"
                    if lswi_script.exists():
                        result = subprocess.run(
                            ["bash", str(lswi_script), str(year)],
                            cwd=str(rs_path),
                            capture_output=True,
                            text=True,
                            env=dict(os.environ, DATA_DIR=str(workdir), BALI_BASE_DIR=str(workdir)),
                        )
                        if result.returncode != 0:
                            loguru_logger.warning(f"LSWI computation warning: {result.stderr}")
                        else:
                            loguru_logger.info("LSWI computation completed")
                
                # Step 3: Merge L30 and S30
                if "merge" in steps:
                    loguru_logger.info("Step 3: Merging L30 and S30 data...")
                    # Run merger.py for each DOY
                    from merger import main as merge_main
                    import argparse
                    
                    # Run merger for frequency intervals
                    half_length = frequency // 2 if overlap else frequency
                    doy_range = range(half_length, 365, half_length) if overlap else range(0, 365, frequency)
                    
                    for doy in doy_range:
                        if doy >= 365:
                            continue
                        loguru_logger.info(f"Merging DOY {doy}...")
                        original_argv = sys.argv
                        merge_args = [
                            "--doy", str(doy),
                            "--year", str(year),
                            "--frequency", str(half_length if overlap else frequency),
                            "--outdir", config.get("outdir", "mosaic_optical/merged_L30_S30"),
                            "--index", index
                        ]
                        if overlap:
                            merge_args.append("--overlap")
                        sys.argv = ["merger.py"] + merge_args
                        try:
                            merge_main()
                        finally:
                            sys.argv = original_argv
                    
                    loguru_logger.info("Merging completed")
                
                # Step 4: Count valid values
                if "count_valid" in steps:
                    loguru_logger.info("Step 4: Counting valid values...")
                    from count_valid import main as count_main
                    original_argv = sys.argv
                    count_args = [
                        "--year", str(year),
                        "--frequency", str(frequency),
                        "--index", index
                    ]
                    if overlap:
                        count_args.append("--overlap")
                    sys.argv = ["count_valid.py"] + count_args
                    try:
                        count_main()
                    finally:
                        sys.argv = original_argv
                    loguru_logger.info("Valid value counting completed")
                
                job.status = JobStatus.COMPLETED
                job.completed_at = datetime.utcnow()
                job.job_metadata = {"steps_executed": steps, "year": year, "sensor": sensor}
                loguru_logger.info(f"Completed RS preprocessing job {job.id}")
                
            finally:
                os.chdir(original_cwd)
            
        except Exception as e:
            job.status = JobStatus.FAILED
            job.error_message = str(e)
            job.completed_at = datetime.utcnow()
            if loguru_logger:
                loguru_logger.error(f"Failed RS preprocessing job {job.id}: {e}")
            else:
                print(f"Failed RS preprocessing job {job.id}: {e}")
        finally:
            self.db_session.commit()
    
    def execute_geoserver_publish(self, job: Job, config: Dict[str, Any]):
        """Execute GeoServer publishing step - convert inference TIFs to GeoServer layers"""
        self._refresh_env()
        job.status = JobStatus.RUNNING
        job.started_at = datetime.utcnow()
        self.db_session.commit()
        
        std_logger = None
        loguru_logger = None
        
        try:
            std_logger, loguru_logger = setup_logging(
                self.db_session,
                "geoserver_publish",
                job.id,
                settings.LOG_LEVEL
            )
            
            loguru_logger.info(f"Starting GeoServer publish job {job.id}")
            
            # Get configuration
            input_dir = config.get("input_dir", "results/inference")
            output_format = config.get("output_format", "vector")  # "vector" or "raster"
            output_dir = config.get("output_dir")
            class_value = config.get("class_value", 1)  # 1 = rice, 0 = non-rice
            pattern = config.get("pattern", "*_class_xgb.tif")
            
            # Resolve paths
            base_dir = Path(settings.DATA_BASE_DIR or settings.BALI_BASE_DIR or "data")
            input_path = base_dir / input_dir if not Path(input_dir).is_absolute() else Path(input_dir)
            
            if not input_path.exists():
                raise FileNotFoundError(f"Input directory not found: {input_path}")
            
            output_path = None
            if output_dir:
                output_path = base_dir / output_dir if not Path(output_dir).is_absolute() else Path(output_dir)
            
            loguru_logger.info(f"Processing inference files from: {input_path}")
            loguru_logger.info(f"Output format: {output_format}")
            
            # Import and run publish script
            from app.services.publish_inference import process_inference_results
            
            results = process_inference_results(
                input_dir=input_path,
                output_format=output_format,
                output_dir=output_path,
                class_value=class_value,
                pattern=pattern
            )
            
            loguru_logger.info(f"Processing complete: {len(results['processed'])}/{results['total']} files processed")
            
            if results["failed"]:
                loguru_logger.warning(f"Failed to process {len(results['failed'])} files: {results['failed']}")
            
            job.status = JobStatus.COMPLETED
            job.completed_at = datetime.utcnow()
            job.job_metadata = {
                "total": results["total"],
                "processed": len(results["processed"]),
                "failed": len(results["failed"]),
                "output_format": output_format
            }
            loguru_logger.info(f"Completed GeoServer publish job {job.id}")
            
        except Exception as e:
            job.status = JobStatus.FAILED
            job.error_message = str(e)
            job.completed_at = datetime.utcnow()
            if loguru_logger:
                loguru_logger.error(f"Failed GeoServer publish job {job.id}: {e}")
            else:
                print(f"Failed GeoServer publish job {job.id}: {e}")
        finally:
            self.db_session.commit()
    
    def execute_full_pipeline(self, pipeline_config: Dict[str, Any]) -> PipelineExecution:
        """Execute a full pipeline with multiple steps"""
        pipeline = PipelineExecution(
            pipeline_name=pipeline_config["name"],
            status=JobStatus.PENDING,
            steps=pipeline_config["steps"]
        )
        self.db_session.add(pipeline)
        self.db_session.commit()
        self.db_session.refresh(pipeline)
        
        try:
            pipeline.status = JobStatus.RUNNING
            pipeline.started_at = datetime.utcnow()
            self.db_session.commit()
            
            results = {}
            for idx, step in enumerate(pipeline_config["steps"]):
                pipeline.current_step = idx
                self.db_session.commit()
                
                step_type = step.get("type")
                step_config = step.get("config", {})
                step_name = step.get("name", f"step_{idx}")
                
                if step_type == "sentinel_download":
                    job = self.create_job("sentinel_download", step_config)
                    self.execute_sentinel_download(job, step_config)
                    results[step_name] = {
                        "job_id": job.id, 
                        "status": job.status.value,
                        "error": job.error_message
                    }
                    
                elif step_type == "rice_training":
                    job = self.create_job("rice_training", step_config)
                    self.execute_rice_training(job, step_config)
                    results[step_name] = {
                        "job_id": job.id, 
                        "status": job.status.value,
                        "error": job.error_message
                    }
                    
                elif step_type == "rice_inference":
                    job = self.create_job("rice_inference", step_config)
                    self.execute_rice_inference(job, step_config)
                    results[step_name] = {
                        "job_id": job.id, 
                        "status": job.status.value,
                        "error": job.error_message
                    }
                    
                elif step_type == "rs_preprocessing":
                    job = self.create_job("rs_preprocessing", step_config)
                    self.execute_rs_preprocessing(job, step_config)
                    results[step_name] = {
                        "job_id": job.id, 
                        "status": job.status.value,
                        "error": job.error_message
                    }
                    
                elif step_type == "geoserver_publish":
                    job = self.create_job("geoserver_publish", step_config)
                    self.execute_geoserver_publish(job, step_config)
                    results[step_name] = {
                        "job_id": job.id, 
                        "status": job.status.value,
                        "error": job.error_message
                    }
                else:
                    results[step_name] = {
                        "status": "skipped",
                        "error": f"Unknown step type: {step_type}"
                    }
                
                # Check if step failed
                if results[step_name]["status"] == "failed":
                    raise Exception(f"Step {step_name} failed: {results[step_name].get('error')}")
            
            pipeline.status = JobStatus.COMPLETED
            pipeline.completed_at = datetime.utcnow()
            pipeline.results = results
            
        except Exception as e:
            pipeline.status = JobStatus.FAILED
            pipeline.error_message = str(e)
            pipeline.completed_at = datetime.utcnow()
        
        finally:
            self.db_session.commit()
        
        return pipeline

    def execute_full_pipeline_existing(self, pipeline_id: int, pipeline_config: Dict[str, Any]) -> Optional[PipelineExecution]:
        """Execute a full pipeline using an existing PipelineExecution row (so UI can track it)."""
        pipeline = self.db_session.query(PipelineExecution).filter(PipelineExecution.id == pipeline_id).first()
        if not pipeline:
            return None

        try:
            pipeline.status = JobStatus.RUNNING
            pipeline.started_at = datetime.utcnow()
            self.db_session.commit()

            results: Dict[str, Any] = {}
            for idx, step in enumerate(pipeline_config["steps"]):
                pipeline.current_step = idx
                self.db_session.commit()

                step_type = step.get("type")
                step_config = step.get("config", {})
                step_name = step.get("name", f"step_{idx}")

                # Pre-create job record so UI can follow logs immediately
                job: Optional[Job] = None
                if step_type in ("sentinel_download", "rs_preprocessing", "rice_training", "rice_inference", "geoserver_publish"):
                    job = self.create_job(step_type, step_config)
                    results[step_name] = {"job_id": job.id, "status": job.status.value, "error": None}
                    pipeline.results = results
                    self.db_session.commit()

                if step_type == "sentinel_download":
                    self.execute_sentinel_download(job, step_config)  # type: ignore[arg-type]
                elif step_type == "rs_preprocessing":
                    self.execute_rs_preprocessing(job, step_config)  # type: ignore[arg-type]
                elif step_type == "rice_training":
                    self.execute_rice_training(job, step_config)  # type: ignore[arg-type]
                elif step_type == "rice_inference":
                    self.execute_rice_inference(job, step_config)  # type: ignore[arg-type]
                elif step_type == "geoserver_publish":
                    self.execute_geoserver_publish(job, step_config)  # type: ignore[arg-type]
                else:
                    results[step_name] = {"status": "skipped", "error": f"Unknown step type: {step_type}"}
                    pipeline.results = results
                    self.db_session.commit()

                # Update results with final job status if there was a job
                if job is not None:
                    self.db_session.refresh(job)
                    results[step_name] = {"job_id": job.id, "status": job.status.value, "error": job.error_message}
                    pipeline.results = results
                    self.db_session.commit()

                if results[step_name].get("status") == JobStatus.FAILED.value or results[step_name].get("status") == "failed":
                    raise Exception(f"Step {step_name} failed: {results[step_name].get('error')}")

            pipeline.status = JobStatus.COMPLETED
            pipeline.completed_at = datetime.utcnow()
            pipeline.results = results

        except Exception as e:
            pipeline.status = JobStatus.FAILED
            pipeline.error_message = str(e)
            pipeline.completed_at = datetime.utcnow()
        finally:
            self.db_session.commit()

        return pipeline




