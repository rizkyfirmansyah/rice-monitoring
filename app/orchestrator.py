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
            sys.path.insert(0, str(sentinel_path / "tests"))
            
            # Import sentinel toolkit modules
            from tests.test_sentinel_collection import job as sentinel_job
            
            # Prepare config file
            import yaml
            import tempfile
            
            config = self._normalize_sentinel_config(config)

            # Set working directory if specified
            workdir = config.get("workdir", os.getcwd())
            os.makedirs(workdir, exist_ok=True)
            original_cwd = os.getcwd()
            
            try:
                os.chdir(workdir)
                
                with tempfile.NamedTemporaryFile(mode='w', suffix='.yml', delete=False) as f:
                    yaml.dump(config, f)
                    config_path = f.name
                
                # Execute
                std_logger.info(f"Starting Sentinel download job {job.id}")
                std_logger.info(f"Config: {config}")
                
                # Run the job
                sentinel_job(config=config_path, option=config.get("option", "fetch"))
                
                job.status = JobStatus.COMPLETED
                job.completed_at = datetime.utcnow()
                job.job_metadata = {"config_file": config_path}
                std_logger.info(f"Completed Sentinel download job {job.id}")
                
            finally:
                os.chdir(original_cwd)
                # Clean up temp config file
                if os.path.exists(config_path):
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
                    os.environ["workdir"] = workdir
                
                loguru_logger.info(f"Preprocessing config: year={year}, sensor={sensor}, workdir={workdir}")
                
                # Step 1: Mosaicking
                if "mosaic" in steps:
                    loguru_logger.info("Step 1: Running mosaicking...")
                    # Run mosaicking script
                    import subprocess
                    mosaic_script = rs_path / "run_mosaicer.sh"
                    if mosaic_script.exists():
                        result = subprocess.run(
                            ["bash", str(mosaic_script), sensor, str(year)],
                            cwd=str(rs_path),
                            capture_output=True,
                            text=True
                        )
                        if result.returncode != 0:
                            raise RuntimeError(f"Mosaicking failed: {result.stderr}")
                        loguru_logger.info("Mosaicking completed")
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
                            text=True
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
                            text=True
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

