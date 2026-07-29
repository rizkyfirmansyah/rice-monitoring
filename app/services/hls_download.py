"""
Unified satellite data download service for rice monitoring.

This module provides:
- HLS/ECO: NASA earthaccess (urs.earthdata.nasa.gov) using ~/.netrc
- Sentinel-1/2 primary: Earthdata URS + Copernicus catalogue (catalogue.copernicus.gov.au)
  credentials via ~/.netrc (mounted in Docker as /root/.netrc)
- Sentinel-1/2 catalog: Thredds (optional) → SARA (catalogue.copernicus.gov.au) → CDSE OData.
  Set S1_S2_SKIP_THREDDS=True to skip NCI Thredds when monthly catalogs are unavailable.
- Sentinel-1/2 download (when fullPath is a product name, not HTTP): SARA first
  (~/.netrc or COPERNICUS_USERNAME/PASSWORD), then CDSE OData, then openEO.
  CDSE OData: CDSE_USERNAME + CDSE_PASSWORD (password grant, cdse-public).
  CDSE openEO: CDSE_CLIENT_ID + CDSE_CLIENT_SECRET (OIDC client credentials via openeo package).
"""

from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError, as_completed

from app.services import config_store

_cdse_missing_creds_lock = threading.Lock()
_cdse_missing_creds_warned = False
_cdse_openeo_warn_lock = threading.Lock()
_cdse_openeo_warned = False
_cdse_odata_lock = threading.Lock()
_cdse_odata_token: Optional[str] = None
_cdse_odata_token_expiry_epoch: float = 0.0
_cdse_odata_block_until_epoch: float = 0.0
_cdse_openeo_semaphore = threading.Semaphore(1)
_cdse_openeo_block_until_epoch: float = 0.0
_sara_lock = threading.Lock()
_sara_token: Optional[str] = None
_sara_token_expiry_epoch: float = 0.0

@dataclass(frozen=True)
class HLSDownloadResult:
    outdir: str
    collection: str
    time_bounds: Tuple[str, str]
    bbox: Tuple[float, float, float, float]
    granules_found: int
    files_downloaded: int
    downloaded_files: List[str]


@dataclass(frozen=True)
class CollectionDownloadResult:
    """
    Aggregated result for one or more collections downloaded in a single "Step 1" run.
    All paths are stored under a single base directory: /app/data/sentinel_downloads (by default).
    """
    outdir_base: str
    collections: List[str]
    results_by_collection: Dict[str, Dict[str, Any]]
    downloaded_files: List[str]
    granules_found: int
    files_downloaded: int


@dataclass(frozen=True)
class SentinelToolkitRunResult:
    collection: str
    outdir: str
    years: List[int]
    months: List[int]
    option: str
    files: List[str]
    details: Dict[str, Any]
    downloaded_entries: List[Dict[str, Any]] = field(default_factory=list)


def _months_in_range(start_yyyy_mm_dd: str, end_yyyy_mm_dd: str) -> List[Tuple[int, int]]:
    s = date.fromisoformat(start_yyyy_mm_dd)
    e = date.fromisoformat(end_yyyy_mm_dd)
    months: List[Tuple[int, int]] = []
    y, m = s.year, s.month
    while (y, m) <= (e.year, e.month):
        months.append((y, m))
        if m == 12:
            y += 1
            m = 1
        else:
            m += 1
    return months


def _looks_like_http_url(path_or_url: str) -> bool:
    t = str(path_or_url or "").strip().lower()
    return t.startswith("http://") or t.startswith("https://")


def _local_sentinel_product_path(collection: str, year_dir: Path, catalog_name: str) -> Path:
    """
    On-disk path for a Sentinel product. CDSE/SARA catalogue entries often use a .SAFE Name while
    the OData download is a zip archive. Normalize .SAFE names to .zip so we don't store both
    .SAFE and .zip representations for the same Sentinel granule.
    """
    name = Path(str(catalog_name)).name
    c = str(collection).lower()
    if c in ("s1", "s2") and name.lower().endswith(".safe"):
        return year_dir / (Path(name).stem + ".zip")
    return year_dir / name


def _nonempty_file(path: Path) -> bool:
    """True if path exists, is a regular file, and has size > 0."""
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _catalog_df_empty(rc: Any) -> bool:
    """True when a catalog GeoDataFrame is missing or has zero rows."""
    if rc is None:
        return True
    try:
        return int(len(rc)) == 0
    except Exception:
        return True


class SentinelToolkitService:
    """
    Notes:
    - `S1` uses SNAP GPT for processing (via `pre_processing.process_with_snap`), which requires
      `GPT_EXE` to exist inside the container.
    - Output layout is normalized under: <outdir_base>/<collection>/<YYYY>/...
    """

    def __init__(
        self,
        *,
        outdir_base: str = "/app/data/intermediary/sentinel_downloads",
        search_method: str = "intersect",
        overlap: float = 10.0,
        logger: Optional[Any] = None,
    ):
        self.outdir_base = str(outdir_base)
        self.search_method = str(search_method)
        self.overlap = float(overlap)
        self.logger = logger

    def run(
        self,
        *,
        collection: str,
        bounds: Any,
        time_bounds: Any,
        option: str = "fetch",
        db_session: Optional[Any] = None,
        job_id: Optional[int] = None,
        process_entries: Optional[List[Dict[str, Any]]] = None,
    ) -> SentinelToolkitRunResult:
        col = str(collection).lower().strip()
        if col not in ("s1", "s2"):
            raise ValueError(f"SentinelToolkitService supports only s1/s2, got: {collection!r}")

        option_norm = str(option).lower().strip()
        if option_norm not in ("fetch", "download", "process", "metadata"):
            raise ValueError(f"Unsupported option for SentinelToolkitService: {option!r}")
        if option_norm == "process" and col not in ("s1", "s2"):
            raise ValueError("SentinelToolkitService process-only mode is supported for S1/S2 only")

        years: List[int] = []
        months: List[int] = []
        if time_bounds:
            start_date, end_date = _parse_time_bounds(time_bounds)
            ym = _months_in_range(start_date, end_date)
            years = sorted({y for y, _ in ym})
            months = sorted({m for _, m in ym})

        out_base = Path(self.outdir_base) / col
        out_base.mkdir(parents=True, exist_ok=True)

        # Import vendored toolkit modules (no tests, no subprocess)
        from app.services.sentinel_toolkit_lib.build_catalog import get_data_collection, get_SARA_collection
        from app.services.sentinel_toolkit_lib.common import convert_to_COG, fetch_file
        from app.services.sentinel_toolkit_lib.pre_processing import process_with_snap
        from app.services.sentinel_toolkit_lib.validate_cloud_optimized_geotiff import validate

        produced_files: List[str] = []
        downloaded_entries: List[Dict[str, Any]] = []
        downloaded_entry_paths: set[str] = set()
        summary: Dict[str, Any] = {
            "requested": {"collection": col, "years": years, "months": months, "option": option},
            "downloaded_zips": 0,
            "processed_tifs": 0,
            "skipped_existing": 0,
            "skipped_db": 0,
            "skipped_processing": 0,
            "corrupt_tifs_removed": 0,
            "errors": [],
        }

        def _db_get_existing(collection_uc: str, filename: str) -> Optional[str]:
            if db_session is None:
                return None
            try:
                from app.database import ImageryFile

                row = (
                    db_session.query(ImageryFile)
                    .filter(ImageryFile.collection == collection_uc, ImageryFile.filename == filename)
                    .first()
                )
                return str(row.path) if row and row.path else None
            except Exception:
                return None

        def _db_upsert(
            collection_uc: str,
            filename: str,
            path: Path,
            extra: Optional[Dict[str, Any]] = None,
            status: Optional[str] = None,
        ) -> None:
            if db_session is None:
                return
            try:
                from app.database import ImageryFile

                existing = (
                    db_session.query(ImageryFile)
                    .filter(ImageryFile.collection == collection_uc, ImageryFile.filename == filename)
                    .first()
                )
                if existing is not None:
                    # Best-effort update path/size/job
                    existing.path = str(path)
                    existing.size_bytes = int(path.stat().st_size) if path.exists() else existing.size_bytes
                    existing.job_id = int(job_id) if job_id is not None else existing.job_id
                    if status:
                        existing.status = str(status)
                    if extra:
                        existing.extra = {**(existing.extra or {}), **extra}
                else:
                    db_session.add(
                        ImageryFile(
                            job_id=int(job_id) if job_id is not None else None,
                            collection=collection_uc,
                            filename=filename,
                            path=str(path),
                            size_bytes=int(path.stat().st_size) if path.exists() else None,
                            status=str(status) if status else "downloaded",
                            extra=extra or None,
                        )
                    )
                db_session.commit()
            except Exception:
                try:
                    db_session.rollback()
                except Exception:
                    pass

        def _s1_tif_is_fully_readable(tif_path: Path) -> bool:
            from app.services.rs_mapper_lib.s1_validate import gdal_can_decode_entire_geotiff

            ok, err = gdal_can_decode_entire_geotiff(tif_path)
            if not ok and self.logger:
                self.logger.warning(
                    f"[sentinel_toolkit_lib] S1 GeoTIFF failed decode validation: {tif_path.name} — {err[:300]}"
                )
            return ok

        def _s1_tif_is_usable(tif_path: Path) -> bool:
            """Fast metadata/sample check for skip-existing (avoid full-file GDAL decode per scene)."""
            if not _nonempty_file(tif_path):
                return False
            from app.services.rs_mapper_lib.s1_validate import validate_s1_geotiff_readable

            ok, err = validate_s1_geotiff_readable(tif_path)
            if not ok and self.logger:
                self.logger.warning(
                    f"[sentinel_toolkit_lib] S1 GeoTIFF failed quick validation: {tif_path.name} — {err[:300]}"
                )
            return ok

        def _remove_corrupt_s1_tif(tif_path: Path) -> None:
            if self.logger:
                self.logger.warning(
                    f"[sentinel_toolkit_lib] Removing corrupt S1 GeoTIFF to allow re-download/reprocess: "
                    f"{tif_path.name}"
                )
            try:
                tif_path.unlink(missing_ok=True)
            except Exception:
                pass
            summary["corrupt_tifs_removed"] = int(summary.get("corrupt_tifs_removed") or 0) + 1
            if db_session is None:
                return
            try:
                from app.database import ImageryFile

                row = (
                    db_session.query(ImageryFile)
                    .filter(ImageryFile.collection == "S1", ImageryFile.filename == tif_path.name)
                    .first()
                )
                if row is not None:
                    row.status = "corrupt"
                    db_session.commit()
            except Exception:
                try:
                    db_session.rollback()
                except Exception:
                    pass

        def _process_zip_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
            local_zip = Path(str(entry.get("path") or ""))
            direction = str(entry.get("direction") or "").strip() or None
            if col != "s1":
                direction = None
            if not local_zip.exists() or local_zip.stat().st_size == 0:
                return {"zip": str(local_zip), "status": "missing", "error": "missing_zip"}

            local_tif = local_zip.with_suffix(".tif")
            if local_tif.exists() and local_tif.stat().st_size > 0:
                if _s1_tif_is_usable(local_tif):
                    return {"zip": str(local_zip), "tif": str(local_tif), "status": "exists"}
                if self.logger:
                    self.logger.warning(
                        f"[sentinel_toolkit_lib] Removing corrupt S1 GeoTIFF and re-running SNAP: {local_tif.name}"
                    )
                try:
                    local_tif.unlink(missing_ok=True)
                except Exception:
                    pass

            rc_code = process_with_snap(str(local_zip), str(local_tif), GEO_BOUNDS=bounds, direction=direction)
            if rc_code != 0 or not local_tif.exists():
                return {"zip": str(local_zip), "status": "error", "error": "process_failed"}
            if not _s1_tif_is_fully_readable(local_tif):
                try:
                    local_tif.unlink(missing_ok=True)
                except Exception:
                    pass
                return {"zip": str(local_zip), "status": "error", "error": "corrupt_snap_output"}

            # Validate/COG (best-effort)
            try:
                errors, _ = validate(str(local_tif))
                if errors:
                    convert_to_COG(str(local_tif))
            except Exception:
                pass

            return {"zip": str(local_zip), "tif": str(local_tif), "status": "processed"}

        if option_norm == "process":
            # Process existing zips (from prior download step).
            entries = list(process_entries or [])
            if not entries:
                # Fallback: scan local S1 year folders for zips.
                year_dirs: List[Path] = []
                if years:
                    year_dirs = [out_base / str(y) for y in years]
                else:
                    year_dirs = [p for p in out_base.iterdir() if p.is_dir()]
                for yd in year_dirs:
                    for zp in sorted(yd.glob("*.zip")):
                        entries.append({"path": str(zp), "direction": None})

            max_workers = max(1, int(config_store.get_int("S1_MAX_WORKERS", 1)))
            if max_workers <= 1:
                results = [_process_zip_entry(e) for e in entries]
            else:
                results = []
                with ThreadPoolExecutor(max_workers=max_workers) as pool:
                    futures = [pool.submit(_process_zip_entry, e) for e in entries]
                    for fut in as_completed(futures):
                        results.append(fut.result())

            for res in results:
                status = res.get("status")
                zip_path = str(res.get("zip") or "")
                tif_path = str(res.get("tif") or "")
                if status == "processed":
                    summary["processed_tifs"] += 1
                    if tif_path:
                        produced_files.append(tif_path)
                        _db_upsert(col.upper(), Path(tif_path).name, Path(tif_path), extra={"source": "sentinel_toolkit_lib"}, status="downloaded")
                    # Remove the zip after successful processing (keeps disk usage down)
                    if zip_path:
                        try:
                            Path(zip_path).unlink(missing_ok=True)
                        except Exception:
                            pass
                elif status == "exists":
                    summary["skipped_existing"] += 1
                    if tif_path:
                        produced_files.append(tif_path)
                        _db_upsert(col.upper(), Path(tif_path).name, Path(tif_path), extra={"source": "sentinel_toolkit_lib"}, status="downloaded")
                else:
                    summary["errors"].append(f"{res.get('error')}:{zip_path}")

            return SentinelToolkitRunResult(
                collection=col,
                outdir=str(out_base),
                years=[int(y) for y in years],
                months=[int(m) for m in months],
                option=str(option),
                files=sorted(set(produced_files)),
                downloaded_entries=downloaded_entries,
                details=summary,
            )

        for year in years:
            year_dir = out_base / str(year)
            year_dir.mkdir(parents=True, exist_ok=True)

            for month in months:
                if self.logger:
                    self.logger.info(f"[sentinel_toolkit_lib] {col}: year={year} month={month} searching...")

                # Default behavior: skip Thredds for S1/S2 and use Copernicus catalog path first
                # This avoids frequent 404/monthly catalog gaps from Thredds in cron runs
                skip_thredds = bool(config_store.get_bool_env_first("S1_S2_SKIP_THREDDS", True))
                rc = None
                catalog_source = "unknown"
                if not (col in ("s1", "s2") and skip_thredds):
                    try:
                        rc = get_data_collection(
                            collection=col,
                            yyyy=int(year),
                            mm=int(month),
                            bbox=bounds,
                            search_method=self.search_method,
                        )
                        if not _catalog_df_empty(rc):
                            catalog_source = "thredds"
                        else:
                            rc = None
                    except Exception as e:
                        if self.logger:
                            self.logger.info(
                                f"[sentinel_toolkit_lib] {col}: Thredds catalog unavailable for {year}-{month}: {e}. "
                                "Continuing with Copernicus fallback."
                            )
                        rc = None
                elif self.logger:
                    self.logger.info(
                        f"[sentinel_toolkit_lib] {col}: skipping Thredds for {year}-{month} "
                        "(S1_S2_SKIP_THREDDS=true); using Copernicus fallback."
                    )

                # CDSE OData (public, global) — preferred for S1/S2 outside AU Thredds mirror.
                if _catalog_df_empty(rc) and bool(config_store.get_bool_env_first("S1_S2_USE_CDSE_CATALOG", True)):
                    try:
                        rc = get_cdse_collection(
                            collection=col,
                            yyyy=int(year),
                            mm=int(month),
                            bounds=bounds,
                            search_method=self.search_method,
                            logger=self.logger,
                        )
                        if not _catalog_df_empty(rc):
                            catalog_source = "cdse"
                    except Exception as e:
                        if self.logger:
                            self.logger.warning(
                                f"[sentinel_toolkit_lib] {col}: CDSE catalog error for {year}-{month}: {e}"
                            )
                        rc = None

                # SARA (catalogue.copernicus.gov.au) — AU Copernicus; may return empty outside AU coverage.
                if _catalog_df_empty(rc):
                    try:
                        rc = get_SARA_collection(
                            collection=col,
                            yyyy=int(year),
                            mm=int(month),
                            bbox=bounds,
                            search_method=self.search_method,
                            outdir=str(year_dir),
                            fetch=False,
                        )
                        if not _catalog_df_empty(rc):
                            catalog_source = "sara"
                            if self.logger:
                                self.logger.info(
                                    f"[sentinel_toolkit_lib] {col}: using SARA catalog for {year}-{month} ({len(rc)} products)"
                                )
                        else:
                            rc = None
                            if self.logger:
                                self.logger.info(
                                    f"[sentinel_toolkit_lib] {col}: SARA catalog returned 0 products for {year}-{month}"
                                )
                    except Exception as e:
                        if self.logger:
                            self.logger.warning(
                                f"[sentinel_toolkit_lib] {col}: SARA catalog unavailable for {year}-{month}: {e}"
                            )
                        rc = None

                if _catalog_df_empty(rc):
                    if self.logger:
                        self.logger.info(
                            f"[sentinel_toolkit_lib] {col}: no catalog for {year}-{month} "
                            "(Thredds unavailable/skipped; CDSE OData and SARA returned no intersecting products). "
                            "For downloads after catalog discovery, set CDSE_USERNAME/CDSE_PASSWORD "
                            "(dataspace.copernicus.eu) and/or COPERNICUS_USERNAME/COPERNICUS_PASSWORD in .env."
                        )
                    continue

                # Apply overlap threshold if present
                n_before_overlap = len(rc) if rc is not None else 0
                try:
                    if "overlap" in rc.columns and rc is not None:
                        rc = rc[rc["overlap"] >= float(self.overlap)].reset_index(drop=True)
                        if self.logger and n_before_overlap > 0 and len(rc) == 0:
                            self.logger.info(
                                f"[sentinel_toolkit_lib] {col}: overlap filter ({self.overlap}%) removed all {n_before_overlap} products for {year}-{month}. Try lowering OVERLAP."
                            )
                except Exception:
                    pass

                if rc is None or len(rc) == 0:
                    continue

                if self.logger:
                    self.logger.info(
                        f"[sentinel_toolkit_lib] {col}: {year}-{month} found {len(rc)} products"
                    )

                # S1/S2: batch-download products in parallel (one task per unique local path; no duplicates)
                if col in ("s1", "s2") and option_norm != "metadata":
                    download_tasks: List[Tuple[str, Path, str, str]] = []
                    seen_local_zip: set = set()  # avoid same product queued twice (e.g. catalog duplicate rows)
                    for _, row in rc.iterrows():
                        filename = str(row.get("filename") or "")
                        full_path = str(row.get("fullPath") or "")
                        direction = str(row.get("direction") or "").strip()
                        local_name = Path(filename).name if filename else Path(full_path).name
                        if not local_name:
                            continue
                        local_zip = _local_sentinel_product_path(col, year_dir, local_name)
                        if local_zip in seen_local_zip:
                            continue
                        local_tif = year_dir / (Path(local_name).stem + ".tif")
                        collection_uc = col.upper()
                        final_name = local_zip.name if col == "s2" else local_tif.name
                        final_path = local_zip if col == "s2" else local_tif
                        existing_path = _db_get_existing(collection_uc, final_name)
                        if existing_path:
                            ep = Path(existing_path)
                            if _nonempty_file(ep):
                                continue
                        if _nonempty_file(final_path):
                            continue
                        if _nonempty_file(local_tif):
                            continue
                        if _nonempty_file(local_zip):
                            continue
                        seen_local_zip.add(local_zip)
                        download_tasks.append((full_path, local_zip, local_name, direction))

                    if download_tasks:
                        workers_key = "S2_DOWNLOAD_WORKERS" if col == "s2" else "S1_DOWNLOAD_WORKERS"
                        n_workers = min(
                            len(download_tasks),
                            max(1, config_store.get_int(workers_key, 4)),
                        )

                        def _download_one(task: Tuple[str, Path, str, str]) -> Tuple[bool, str, Path, str, str]:
                            fp, lz, ln, dr = task
                            if _looks_like_http_url(fp):
                                ok = fetch_file(fp, str(lz))
                                if not ok:
                                    if self.logger:
                                        self.logger.info(
                                            f"[sentinel_toolkit_lib] Primary download failed, trying fallback for {ln}"
                                        )
                                    ok = _fetch_sentinel_product(
                                        ln,
                                        str(lz),
                                        logger=self.logger,
                                        requested_bounds=bounds,
                                        catalog_source=catalog_source,
                                        collection=col,
                                    )
                            else:
                                if self.logger:
                                    self.logger.debug(
                                        f"[sentinel_toolkit_lib] No HTTP URL for {ln}; "
                                        f"downloading via {catalog_source} catalog backend"
                                    )
                                ok = _fetch_sentinel_product(
                                    ln,
                                    str(lz),
                                    logger=self.logger,
                                    requested_bounds=bounds,
                                    catalog_source=catalog_source,
                                    collection=col,
                                )
                            return (ok, fp, lz, ln, dr)

                        with ThreadPoolExecutor(max_workers=n_workers) as executor:
                            results = list(executor.map(_download_one, download_tasks))
                        n_fail = 0
                        for ok, full_path, local_zip, local_name, direction in results:
                            if ok:
                                summary["downloaded_zips"] += 1
                                downloaded_entries.append({"path": str(local_zip), "direction": direction})
                                downloaded_entry_paths.add(str(local_zip))
                                if self.logger:
                                    self.logger.info(
                                        f"[sentinel_toolkit_lib] Downloaded {local_name}"
                                    )
                            else:
                                n_fail += 1
                                summary["errors"].append(f"download_failed:{local_name}")
                                if self.logger:
                                    self.logger.debug(
                                        f"[sentinel_toolkit_lib] Download failed for {local_name}"
                                    )
                        if n_fail == len(download_tasks) and n_fail > 0 and self.logger:
                            self.logger.error(
                                f"[sentinel_toolkit_lib] {col}: all {n_fail} downloads failed for "
                                f"{year}-{month} (catalog={catalog_source}). "
                                "SARA: ~/.netrc or COPERNICUS_USERNAME/COPERNICUS_PASSWORD. "
                                "CDSE (recent S1 often CDSE-only): CDSE_USERNAME/CDSE_PASSWORD via "
                                "download.dataspace.copernicus.eu."
                            )

                for _, row in rc.iterrows():
                    filename = str(row.get("filename") or "")
                    full_path = str(row.get("fullPath") or "")
                    direction = str(row.get("direction") or "").strip()

                    # Toolkit sometimes puts dataset id in "filename"; fall back to basename of fullPath.
                    local_name = Path(filename).name if filename else Path(full_path).name
                    if not local_name:
                        continue

                    local_zip = _local_sentinel_product_path(col, year_dir, local_name)
                    local_tif = year_dir / (Path(local_name).stem + ".tif")

                    # DB-driven skip: if we already have the final artifact recorded, and it's present on disk,
                    # skip download/processing.
                    collection_uc = col.upper()
                    if col == "s2":
                        final_name = local_zip.name
                        final_path = local_zip
                    else:
                        # S1 final artifact is usually a GeoTIFF after SNAP
                        final_name = local_tif.name
                        final_path = local_tif

                    existing_path = _db_get_existing(collection_uc, final_name)
                    if existing_path and _nonempty_file(Path(existing_path)):
                        existing_p = Path(existing_path)
                        if col == "s1" and not _s1_tif_is_usable(existing_p):
                            _remove_corrupt_s1_tif(existing_p)
                        else:
                            summary["skipped_db"] += 1
                            produced_files.append(str(existing_p))
                            continue
                    # If file exists on disk but DB doesn't know, register and skip when valid.
                    if _nonempty_file(final_path):
                        if col == "s1" and not _s1_tif_is_usable(final_path):
                            _remove_corrupt_s1_tif(final_path)
                        else:
                            _db_upsert(collection_uc, final_name, final_path, extra={"source": "sentinel_toolkit_lib"})
                            if str(final_path) not in downloaded_entry_paths:
                                summary["skipped_existing"] += 1
                            produced_files.append(str(final_path))
                            continue

                    # S1: skip only when GeoTIFF is fully readable (not merely present/non-empty).
                    if col == "s1" and _nonempty_file(local_tif):
                        if _s1_tif_is_usable(local_tif):
                            summary["skipped_existing"] += 1
                            _db_upsert(collection_uc, local_tif.name, local_tif, extra={"source": "sentinel_toolkit_lib"})
                            produced_files.append(str(local_tif))
                            continue
                        _remove_corrupt_s1_tif(local_tif)

                    if option_norm == "metadata":
                        # metadata mode does not fetch/process; just report what's there
                        continue

                    # Download if needed (retry when zip/tif is missing, zero-byte, or corrupt S1 tif)
                    s1_needs_download = col == "s1" and (
                        not _nonempty_file(local_zip)
                        and (not _nonempty_file(local_tif) or not _s1_tif_is_usable(local_tif))
                    )
                    generic_needs_download = col != "s1" and not _nonempty_file(local_zip) and not _nonempty_file(local_tif)
                    if s1_needs_download or generic_needs_download:
                        if _looks_like_http_url(full_path):
                            ok = fetch_file(full_path, str(local_zip))
                            if not ok:
                                if self.logger:
                                    self.logger.info(
                                        f"[sentinel_toolkit_lib] Primary download failed, trying fallback for {local_name}"
                                    )
                                ok = _fetch_sentinel_product(
                                    local_name,
                                    str(local_zip),
                                    logger=self.logger,
                                    requested_bounds=bounds,
                                    catalog_source=catalog_source,
                                    collection=col,
                                )
                        else:
                            if self.logger:
                                self.logger.debug(
                                    f"[sentinel_toolkit_lib] No HTTP URL for {local_name}; "
                                    f"downloading via {catalog_source} catalog backend"
                                )
                            ok = _fetch_sentinel_product(
                                local_name,
                                str(local_zip),
                                logger=self.logger,
                                requested_bounds=bounds,
                                catalog_source=catalog_source,
                                collection=col,
                            )
                        if not ok:
                            summary["errors"].append(f"download_failed:{local_name}")
                            if self.logger:
                                self.logger.debug(
                                    f"[sentinel_toolkit_lib] Download failed for {local_name}"
                                )
                            continue
                        summary["downloaded_zips"] += 1
                        downloaded_entries.append({"path": str(local_zip), "direction": direction})
                        downloaded_entry_paths.add(str(local_zip))

                    # openEO fallback produces .tif directly (already processed); skip SNAP
                    if _nonempty_file(local_tif) and not _nonempty_file(local_zip):
                        summary["processed_tifs"] += 1
                        _db_upsert(collection_uc, local_tif.name, local_tif, extra={"source": "openeo"})
                        produced_files.append(str(local_tif))
                        continue

                    if not _nonempty_file(local_zip):
                        summary["errors"].append(f"missing_zip_after_download:{local_zip}")
                        continue

                    if option_norm == "download":
                        if str(local_zip) not in downloaded_entry_paths:
                            downloaded_entries.append({"path": str(local_zip), "direction": direction})
                            downloaded_entry_paths.add(str(local_zip))
                        produced_files.append(str(local_zip))
                        continue

                    if col == "s2":
                        summary["skipped_processing"] += 1
                        _db_upsert(collection_uc, local_zip.name, local_zip, extra={"source": "sentinel_toolkit_lib"})
                        produced_files.append(str(local_zip))
                        continue

                    # Process S1 via SNAP to GeoTIFF when input is a .zip.
                    if col == "s1" and local_zip.suffix.lower() == ".zip":
                        proc_res = _process_zip_entry({"path": str(local_zip), "direction": direction})
                        if proc_res.get("status") not in ("processed", "exists"):
                            summary["errors"].append(f"process_failed:{local_zip.name}")
                            continue
                        summary["processed_tifs"] += 1

                        keep_zip = config_store.get_bool("S1_KEEP_SOURCE_ZIP", False)
                        if not keep_zip:
                            try:
                                local_zip.unlink(missing_ok=True)
                            except Exception:
                                pass

                        _db_upsert(
                            collection_uc,
                            local_tif.name,
                            local_tif,
                            extra={"source": "sentinel_toolkit_lib"},
                            status="processed",
                        )
                        produced_files.append(str(local_tif))
                    else:
                        _db_upsert(collection_uc, local_zip.name, local_zip, extra={"source": "sentinel_toolkit_lib"})
                        produced_files.append(str(local_zip))

        return SentinelToolkitRunResult(
            collection=col,
            outdir=str(out_base),
            years=[int(y) for y in years],
            months=[int(m) for m in months],
            option=str(option),
            files=sorted(set(produced_files)),
            downloaded_entries=downloaded_entries,
            details=summary,
        )


def _copernicus_au_credentials() -> Tuple[Optional[str], Optional[str]]:
    """Credentials for catalogue.copernicus.gov.au (SARA): ~/.netrc first, then .env."""
    try:
        from netrc import netrc

        entry = netrc().hosts.get("catalogue.copernicus.gov.au")
        if entry and str(entry[0]).strip() and str(entry[2]).strip():
            return str(entry[0]), str(entry[2])
    except Exception:
        pass
    user = config_store.get_str("COPERNICUS_USERNAME", "")
    password = config_store.get_str("COPERNICUS_PASSWORD", "")
    if str(user).strip() and str(password).strip():
        return user, password
    return None, None


def _sentinel_download_timeout_sec(collection: Optional[str] = None) -> int:
    col = str(collection or "").lower().strip()
    if col == "s1":
        return max(120, config_store.get_int("S1_DOWNLOAD_TIMEOUT_SEC", 3600))
    if col == "s2":
        return max(120, config_store.get_int("S2_DOWNLOAD_TIMEOUT_SEC", 1800))
    return max(120, config_store.get_int("SENTINEL_DOWNLOAD_TIMEOUT_SEC", 3600))


def _http_download_stream(
    *,
    url: str,
    headers: Dict[str, str],
    local_path: str,
    timeout_sec: int,
    logger: Optional[Any] = None,
    label: str = "",
) -> bool:
    """GET with manual redirect handling so Authorization survives cross-host redirects."""
    try:
        import requests
    except ImportError:
        return False

    try:
        resp = requests.get(
            url,
            headers=headers,
            stream=True,
            timeout=timeout_sec,
            allow_redirects=False,
        )
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
        if logger:
            logger.warning(f"{label} download connection error: {e}")
        return False

    redirect_guard = 0
    while resp.status_code in (301, 302, 303, 307, 308) and redirect_guard < 8:
        redirect_guard += 1
        redirect_url = resp.headers.get("Location")
        if not redirect_url:
            break
        try:
            resp = requests.get(
                redirect_url,
                headers=headers,
                stream=True,
                timeout=timeout_sec,
                allow_redirects=False,
            )
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            if logger:
                logger.warning(f"{label} redirect download failed: {e}")
            return False

    if resp.status_code != 200:
        detail = ""
        try:
            detail = (resp.text or "")[:200]
        except Exception:
            pass
        if logger:
            logger.warning(f"{label} download HTTP {resp.status_code}: {detail}")
        return False

    Path(local_path).parent.mkdir(parents=True, exist_ok=True)
    tmp = f"{local_path}.part.{uuid.uuid4().hex}"
    try:
        with open(tmp, "wb") as f:
            for chunk in resp.iter_content(chunk_size=8 * 1024 * 1024):
                if chunk:
                    f.write(chunk)
        os.replace(tmp, local_path)
        return Path(local_path).exists() and Path(local_path).stat().st_size > 0
    except Exception as e:
        if logger:
            logger.warning(f"{label} write failed: {e}")
        try:
            Path(tmp).unlink(missing_ok=True)
        except Exception:
            pass
        return False


def _fetch_sentinel_product(
    product_name: str,
    local_path: str,
    logger: Optional[Any] = None,
    requested_bounds: Optional[Any] = None,
    catalog_source: Optional[str] = None,
    collection: Optional[str] = None,
) -> bool:
    """
    Download a Sentinel product when the catalog row has a product name (not an HTTP URL).

    Order depends on catalog source:
    - cdse catalog: CDSE OData → CDSE openEO (skip SARA; AU catalogue has no matching products)
    - otherwise: SARA → CDSE OData → CDSE openEO
    """
    src = str(catalog_source or "").lower().strip()
    if src != "cdse":
        ok = _fetch_sentinel_from_sara(
            product_name,
            local_path,
            logger=logger,
            collection=collection,
        )
        if ok:
            return True
    return _fetch_sentinel_from_cdse(
        product_name,
        local_path,
        logger=logger,
        requested_bounds=requested_bounds,
        collection=collection,
    )


def _fetch_sentinel_from_sara(
    product_name: str,
    local_path: str,
    logger: Optional[Any] = None,
    collection: Optional[str] = None,
) -> bool:
    """Download via Australian Copernicus catalogue (catalogue.copernicus.gov.au OData)."""
    import urllib.parse

    global _sara_token, _sara_token_expiry_epoch

    try:
        import requests
    except ImportError:
        return False

    username, password = _copernicus_au_credentials()
    if not username or not password:
        if logger:
            logger.debug(
                "SARA download skipped: no catalogue.copernicus.gov.au credentials "
                "(~/.netrc or COPERNICUS_USERNAME/COPERNICUS_PASSWORD)"
            )
        return False

    token_url = "https://auth.copernicus.gov.au/realms/gss/protocol/openid-connect/token"
    catalogue_base = "https://catalogue.copernicus.gov.au/odata/v1"

    token = None
    now = time.time()
    with _sara_lock:
        if _sara_token and now < _sara_token_expiry_epoch:
            token = _sara_token

    if not token:
        try:
            token_resp = requests.post(
                token_url,
                data={
                    "client_id": "copernicus-au-public",
                    "grant_type": "password",
                    "username": username,
                    "password": password,
                },
                timeout=30,
            )
            if token_resp.status_code != 200:
                if logger:
                    logger.warning(
                        f"SARA token failed: {token_resp.status_code}. "
                        "Check ~/.netrc or COPERNICUS_USERNAME/COPERNICUS_PASSWORD."
                    )
                return False
            token = token_resp.json().get("access_token")
            if not token:
                return False
            expires_in = int(token_resp.json().get("expires_in") or 300)
            with _sara_lock:
                _sara_token = token
                _sara_token_expiry_epoch = time.time() + max(60, expires_in - 30)
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            if logger:
                logger.debug(f"SARA token request failed: {e}")
            return False

    headers = {"Authorization": f"Bearer {token}"}
    search_names = [product_name]
    if product_name.endswith(".zip"):
        search_names.append(product_name[:-4] + ".SAFE")
    elif product_name.endswith(".SAFE"):
        search_names.append(product_name[:-5] + ".zip")

    product_id = None
    for name in search_names:
        filter_val = urllib.parse.quote(f"Name eq '{name}'", safe="")
        url = f"{catalogue_base}/Products?$filter={filter_val}"
        try:
            resp = requests.get(url, headers=headers, timeout=30)
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
            continue
        if resp.status_code != 200:
            continue
        values = resp.json().get("value") or []
        if values:
            product_id = values[0].get("Id")
            break

    if not product_id:
        if logger:
            logger.debug(f"SARA: product not found in catalogue.copernicus.gov.au: {product_name}")
        return False

    download_url = f"{catalogue_base}/Products({product_id})/$value"
    ok = _http_download_stream(
        url=download_url,
        headers=headers,
        local_path=local_path,
        timeout_sec=_sentinel_download_timeout_sec(collection),
        logger=logger,
        label="SARA",
    )
    if ok and logger:
        logger.info(f"[sentinel_toolkit_lib] Downloaded {Path(local_path).name} via catalogue.copernicus.gov.au")
    return ok


def _fetch_sentinel_from_cdse(
    product_name: str,
    local_path: str,
    logger: Optional[Any] = None,
    requested_bounds: Optional[Any] = None,
    collection: Optional[str] = None,
) -> bool:
    """
    Fallback: download Sentinel product from Copernicus Data Space Ecosystem (CDSE)
    when catalogue.copernicus.gov.au (SARA) fails.

    Two strategies tried in order:
    1. OData catalogue search + download via catalogue.dataspace.copernicus.eu
       Auth: CDSE_USERNAME + CDSE_PASSWORD (password grant, cdse-public)
    2. openEO batch download via openeo.dataspace.copernicus.eu
       Auth: CDSE_CLIENT_ID + CDSE_CLIENT_SECRET (OIDC client credentials)
    """
    ok = _fetch_sentinel_from_cdse_odata(
        product_name,
        local_path,
        logger=logger,
        collection=collection,
    )
    if ok:
        return True
    return _fetch_sentinel_from_cdse_openeo(
        product_name,
        local_path,
        logger=logger,
        requested_bounds=requested_bounds,
    )


def _fetch_sentinel_from_cdse_odata(
    product_name: str,
    local_path: str,
    logger: Optional[Any] = None,
    collection: Optional[str] = None,
) -> bool:
    """Download via CDSE OData catalogue endpoint (catalogue.dataspace.copernicus.eu)."""
    import urllib.parse
    global _cdse_odata_token, _cdse_odata_token_expiry_epoch, _cdse_odata_block_until_epoch

    try:
        import requests
    except ImportError:
        return False

    token_url = "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
    username = config_store.get_str("CDSE_USERNAME", "")
    password = config_store.get_str("CDSE_PASSWORD", "")

    if not str(username).strip() or not str(password).strip():
        global _cdse_missing_creds_warned
        if logger:
            with _cdse_missing_creds_lock:
                if not _cdse_missing_creds_warned:
                    _cdse_missing_creds_warned = True
                    logger.warning(
                        "CDSE_USERNAME/CDSE_PASSWORD are not set (or empty); Sentinel OData downloads from "
                        "dataspace.copernicus.eu cannot run. Add them to .env or use openEO with "
                        "CDSE_CLIENT_ID/CDSE_CLIENT_SECRET."
                    )
        return False

    token = None
    now = time.time()
    with _cdse_odata_lock:
        if _cdse_odata_token and now < _cdse_odata_token_expiry_epoch:
            token = _cdse_odata_token
        elif now < _cdse_odata_block_until_epoch:
            if logger:
                rem = int(max(1, _cdse_odata_block_until_epoch - now))
                logger.warning(
                    f"CDSE OData auth temporarily cooling down after prior failures (retry in ~{rem}s)."
                )
            return False

    if not token and username and password:
        if logger:
            logger.info(
                f"CDSE OData auth attempt: username_set={bool(str(username).strip())} "
                f"password_set={bool(str(password).strip())} username_len={len(str(username).strip())}"
            )
        token_data = {
            "client_id": "cdse-public",
            "grant_type": "password",
            "username": username,
            "password": password,
        }
        try:
            token_resp = requests.post(token_url, data=token_data, timeout=30)
            if token_resp.status_code == 200:
                token = token_resp.json().get("access_token")
                with _cdse_odata_lock:
                    _cdse_odata_token = token
                    # Password-grant tokens are typically short-lived; keep cache conservative.
                    _cdse_odata_token_expiry_epoch = time.time() + 300
                    _cdse_odata_block_until_epoch = 0.0
            else:
                if logger:
                    logger.warning(
                        f"CDSE OData token failed: {token_resp.status_code}. "
                        "Credentials may be invalid/expired or account not permitted for CDSE password grant."
                    )
                if token_resp.status_code in (401, 403, 429):
                    with _cdse_odata_lock:
                        _cdse_odata_block_until_epoch = time.time() + 30
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
            pass
    if not token:
        return False

    search_names = [product_name]
    if product_name.endswith(".zip"):
        search_names.append(product_name[:-4] + ".SAFE")
    elif product_name.endswith(".SAFE"):
        search_names.append(product_name[:-5] + ".zip")

    catalogue_base = "https://catalogue.dataspace.copernicus.eu/odata/v1"
    download_base = "https://download.dataspace.copernicus.eu/odata/v1"
    headers = {"Authorization": f"Bearer {token}"}

    product_id = None
    for name in search_names:
        filter_val = urllib.parse.quote(f"Name eq '{name}'", safe="")
        url = f"{catalogue_base}/Products?$filter={filter_val}"
        try:
            resp = requests.get(url, headers=headers, timeout=30)
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
            continue
        if resp.status_code != 200:
            continue
        data = resp.json()
        values = data.get("value") or []
        if values:
            product_id = values[0].get("Id")
            break

    if not product_id:
        if logger:
            logger.warning(f"CDSE OData: product not found: {product_name}")
        return False

    # download.dataspace is the actual zip host; catalogue URL 301-redirects and loses auth with auto-redirect
    download_url = f"{download_base}/Products({product_id})/$value"
    ok = _http_download_stream(
        url=download_url,
        headers=headers,
        local_path=local_path,
        timeout_sec=_sentinel_download_timeout_sec(collection),
        logger=logger,
        label="CDSE",
    )
    if ok and logger:
        logger.info(f"[sentinel_toolkit_lib] Downloaded {Path(local_path).name} via dataspace.copernicus.eu")
    return ok


def _fetch_sentinel_from_cdse_openeo(
    product_name: str,
    local_path: str,
    logger: Optional[Any] = None,
    requested_bounds: Optional[Any] = None,
) -> bool:
    """
    Download a Sentinel product via openEO (openeo.dataspace.copernicus.eu).

    Parses the product name to extract date, then searches the CDSE OData catalogue
    for the product's spatial footprint. Downloads the matching datacube as a zip/netCDF
    via an openEO batch job.

    Auth: CDSE_CLIENT_ID + CDSE_CLIENT_SECRET (OIDC client credentials).
    Ref: https://documentation.dataspace.copernicus.eu/APIs/openEO/Python_Client/Python.html
    Ref: https://open-eo.github.io/openeo-python-client/auth.html#authenticate-oidc-client-credentials
    """
    global _cdse_openeo_block_until_epoch
    try:
        import openeo
    except ImportError:
        global _cdse_openeo_warned
        if logger:
            with _cdse_openeo_warn_lock:
                if not _cdse_openeo_warned:
                    _cdse_openeo_warned = True
                    logger.warning("openEO package not installed; CDSE openEO fallback unavailable.")
        return False

    client_id = config_store.get_str("CDSE_CLIENT_ID", "")
    client_secret = config_store.get_str("CDSE_CLIENT_SECRET", "")
    if not client_id or not client_secret:
        if logger:
            logger.warning("CDSE_CLIENT_ID / CDSE_CLIENT_SECRET not set; skipping openEO download")
        return False

    # Parse product name to get collection and date
    pname = Path(product_name).stem
    is_s1 = pname.startswith("S1")
    is_s2 = pname.startswith("S2")
    if not is_s1 and not is_s2:
        return False

    import re
    date_match = re.search(r"(\d{4})(\d{2})(\d{2})T(\d{6})", pname)
    if not date_match:
        if logger:
            logger.debug(f"openEO: cannot parse date from {product_name}")
        return False

    year, month, day = date_match.group(1), date_match.group(2), date_match.group(3)
    product_date = f"{year}-{month}-{day}"

    # Get product footprint from CDSE catalogue (unauthenticated search works)
    bbox = _openeo_get_product_bbox(product_name, logger=logger)
    if bbox is None:
        if logger:
            logger.debug(f"openEO: cannot determine bbox for {product_name}")
        return False

    west, south, east, north = bbox
    # Restrict openEO request to current AOI bounds when available, to avoid large
    # product-footprint jobs that can get cancelled by backend runtime limits.
    if requested_bounds is not None:
        try:
            rw, rs, re, rn = _parse_bbox(requested_bounds)
            iw, ie = max(west, rw), min(east, re)
            is_, in_ = max(south, rs), min(north, rn)
            if iw < ie and is_ < in_:
                west, south, east, north = iw, is_, ie, in_
        except Exception:
            pass

    now = time.time()
    if now < _cdse_openeo_block_until_epoch:
        if logger:
            rem = int(max(1, _cdse_openeo_block_until_epoch - now))
            logger.warning(f"openEO temporarily disabled due to prior 402/429 errors (retry in ~{rem}s).")
        return False

    try:
        _cdse_openeo_semaphore.acquire()
        connection = openeo.connect("openeo.dataspace.copernicus.eu")
        connection.authenticate_oidc_client_credentials(
            client_id=client_id,
            client_secret=client_secret,
        )
    except Exception as e:
        if logger:
            logger.warning(f"openEO auth failed: {e}")
        try:
            _cdse_openeo_semaphore.release()
        except Exception:
            pass
        return False

    try:
        if is_s1:
            collection_id = "SENTINEL1_GRD"
            bands = ["VV", "VH"]
        else:
            collection_id = "SENTINEL2_L2A"
            bands = ["B02", "B03", "B04", "B08"]

        datacube = connection.load_collection(
            collection_id,
            spatial_extent={"west": west, "south": south, "east": east, "north": north},
            temporal_extent=[product_date, product_date],
            bands=bands,
        )

        Path(local_path).parent.mkdir(parents=True, exist_ok=True)
        tmp = f"{local_path}.part.openeo.{uuid.uuid4().hex}"
        if logger:
            logger.info(f"[openEO] Downloading {collection_id} for {product_date} bbox=[{west},{south},{east},{north}]")

        attempts = max(1, int(config_store.get_int("OPENEO_MAX_RETRIES", 3)))
        ok_dl = False
        last_err: Optional[Exception] = None
        for i in range(attempts):
            try:
                datacube.download(tmp, format="GTiff")
                ok_dl = True
                break
            except Exception as e:
                last_err = e
                msg = str(e)
                is_rate = ("429" in msg) or ("max connections reached" in msg.lower()) or ("Too Many Requests" in msg)
                is_transient_backend = (
                    ("504" in msg)
                    or ("Gateway Timeout" in msg)
                    or ("[500]" in msg)
                    or ("Internal:" in msg)
                    or ("SPARK_JOB_CANCELLED" in msg)
                    or ("runaway job" in msg.lower())
                )
                if is_rate or is_transient_backend:
                    if is_rate:
                        wait_s = max(2, int(config_store.get_int("OPENEO_RETRY_WAIT_SECONDS", 5)))
                    else:
                        wait_s = max(10, int(config_store.get_int("OPENEO_RETRY_WAIT_SECONDS_ON_5XX", 30)))
                    if logger:
                        kind = "rate limited" if is_rate else "backend transient error"
                        logger.warning(
                            f"openEO {kind} (attempt {i+1}/{attempts}); retrying in {wait_s}s"
                        )
                    time.sleep(wait_s)
                    continue
                raise
        if not ok_dl and last_err is not None:
            raise last_err

        if Path(tmp).exists() and Path(tmp).stat().st_size > 0:
            # openEO produces a GeoTIFF; rename to .tif if caller expects .zip
            final_path = local_path
            if local_path.endswith(".zip"):
                final_path = local_path[:-4] + ".tif"
            os.replace(tmp, final_path)
            if logger:
                logger.info(f"[openEO] Downloaded {Path(final_path).name}")
            return True

        Path(tmp).unlink(missing_ok=True)
        return False
    except Exception as e:
        if logger:
            logger.warning(f"openEO download failed: {e}")
        msg = str(e)
        if ("402" in msg) or ("PaymentRequired" in msg):
            # Avoid hammering paid endpoint when quota is exhausted.
            _cdse_openeo_block_until_epoch = time.time() + max(
                300, int(config_store.get_int("OPENEO_COOLDOWN_SECONDS_ON_402", 3600))
            )
        elif ("429" in msg) or ("max connections reached" in msg.lower()) or ("Too Many Requests" in msg):
            _cdse_openeo_block_until_epoch = time.time() + max(
                30, int(config_store.get_int("OPENEO_COOLDOWN_SECONDS_ON_429", 120))
            )
        try:
            Path(f"{local_path}.part.openeo.*").unlink(missing_ok=True)
        except Exception:
            pass
        return False
    finally:
        try:
            _cdse_openeo_semaphore.release()
        except Exception:
            pass


def _openeo_get_product_bbox(
    product_name: str, logger: Optional[Any] = None
) -> Optional[Tuple[float, float, float, float]]:
    """Get product bounding box from CDSE OData catalogue (no auth needed for search)."""
    import urllib.parse

    try:
        import requests
    except ImportError:
        return None

    search_names = [product_name]
    stem = Path(product_name).stem
    if product_name.endswith(".zip"):
        search_names.append(stem + ".SAFE")
    elif product_name.endswith(".SAFE"):
        search_names.append(stem + ".zip")

    catalogue_base = "https://catalogue.dataspace.copernicus.eu/odata/v1"
    for name in search_names:
        filter_val = urllib.parse.quote(f"Name eq '{name}'", safe="")
        url = f"{catalogue_base}/Products?$filter={filter_val}"
        try:
            resp = requests.get(url, timeout=30)
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
            continue
        if resp.status_code != 200:
            continue
        data = resp.json()
        values = data.get("value") or []
        if not values:
            continue
        geo = values[0].get("GeoFootprint") or {}
        coords = geo.get("coordinates")
        if not coords:
            continue
        # Flatten all coordinate rings to get bounding box
        try:
            all_pts = []
            def _flatten(c):
                if isinstance(c, (list, tuple)) and len(c) >= 2 and isinstance(c[0], (int, float)):
                    all_pts.append((float(c[0]), float(c[1])))
                elif isinstance(c, (list, tuple)):
                    for item in c:
                        _flatten(item)
            _flatten(coords)
            if all_pts:
                lons = [p[0] for p in all_pts]
                lats = [p[1] for p in all_pts]
                return (min(lons), min(lats), max(lons), max(lats))
        except Exception:
            continue
    return None


def _parse_bbox(bounds: Any) -> Tuple[float, float, float, float]:
    """
    bounds is expected as [[minx, miny], [maxx, maxy]].
    Returns (west, south, east, north).
    """
    if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
        raise ValueError(f"BOUNDS must be [[minx,miny],[maxx,maxy]], got: {bounds!r}")
    p1, p2 = bounds
    if not (isinstance(p1, (list, tuple)) and isinstance(p2, (list, tuple)) and len(p1) == 2 and len(p2) == 2):
        raise ValueError(f"BOUNDS must be [[minx,miny],[maxx,maxy]], got: {bounds!r}")
    minx, miny = float(p1[0]), float(p1[1])
    maxx, maxy = float(p2[0]), float(p2[1])
    west, east = (minx, maxx) if minx <= maxx else (maxx, minx)
    south, north = (miny, maxy) if miny <= maxy else (maxy, miny)
    return west, south, east, north


def _cdse_orbit_direction(attrs: Any) -> str:
    if not isinstance(attrs, list):
        return ""
    for a in attrs:
        if not isinstance(a, dict):
            continue
        if str(a.get("Name") or "") == "orbitDirection" and a.get("Value") is not None:
            return str(a.get("Value")).strip()
    return ""


def _cdse_item_start_datetime(item: Dict[str, Any]) -> Optional[datetime]:
    def _parse_iso_z(s: str) -> Optional[datetime]:
        raw = str(s).strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            return None

    cd = item.get("ContentDate")
    if isinstance(cd, dict) and cd.get("Start"):
        dt = _parse_iso_z(str(cd["Start"]))
        if dt is not None:
            return dt
    od = item.get("OriginDate")
    if od:
        return _parse_iso_z(str(od))
    return None


def get_cdse_collection(
    *,
    collection: str,
    yyyy: int,
    mm: int,
    bounds: Any,
    search_method: str = "intersect",
    logger: Optional[Any] = None,
) -> Optional[Any]:
    """
    Discover S1/S2 products via Copernicus Data Space OData (public catalogue).
    Returns a GeoDataFrame compatible with SARA/Thredds columns used by SentinelToolkitService,
    or None on failure / when disabled via S1_S2_USE_CDSE_CATALOG=false.
    """
    if not bool(config_store.get_bool_env_first("S1_S2_USE_CDSE_CATALOG", True)):
        return None

    col = str(collection).lower().strip()
    if col not in ("s1", "s2"):
        return None

    try:
        import geopandas as gpd
        import requests
        from pyproj import CRS
        from shapely.geometry import box, shape
    except ImportError:
        if logger:
            logger.debug("get_cdse_collection: geopandas/requests/shapely not available")
        return None

    try:
        west, south, east, north = _parse_bbox(bounds)
    except Exception as e:
        if logger:
            logger.debug(f"get_cdse_collection: invalid bounds: {e}")
        return None

    last_day = monthrange(int(yyyy), int(mm))[1]
    start_z = f"{yyyy}-{mm:02d}-01T00:00:00.000Z"
    end_z = f"{yyyy}-{mm:02d}-{last_day:02d}T23:59:59.999Z"

    poly = (
        f"POLYGON(({west} {south},{east} {south},{east} {north},{west} {north},{west} {south}))"
    )
    intersects = f"OData.CSC.Intersects(area=geography'SRID=4326;{poly}')"
    date_f = f"ContentDate/Start gt {start_z} and ContentDate/Start lt {end_z}"

    if col == "s1":
        coll_f = (
            "Collection/Name eq 'SENTINEL-1' and "
            "Attributes/OData.CSC.StringAttribute/any(att:att/Name eq 'productType' and "
            "att/OData.CSC.StringAttribute/Value eq 'IW_GRDH_1S')"
        )
    else:
        coll_f = (
            "Collection/Name eq 'SENTINEL-2' and "
            "Attributes/OData.CSC.StringAttribute/any(att:att/Name eq 'productType' and "
            "att/OData.CSC.StringAttribute/Value eq 'S2MSI2A')"
        )

    filter_str = f"{coll_f} and {intersects} and {date_f}"
    base_url = "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"
    params = {
        "$filter": filter_str,
        "$top": "100",
        "$orderby": "ContentDate/Start asc",
        "$expand": "Attributes",
    }

    rows: List[Dict[str, Any]] = []
    next_url: Optional[str] = None
    try:
        resp = requests.get(base_url, params=params, timeout=120)
        if resp.status_code != 200:
            if logger:
                logger.warning(
                    f"CDSE catalogue HTTP {resp.status_code} for {yyyy}-{mm:02d} "
                    f"(response snippet: {resp.text[:200]!r})"
                )
            return None
        data = resp.json()
    except Exception as e:
        if logger:
            logger.warning(f"CDSE catalogue request failed for {yyyy}-{mm:02d}: {e}")
        return None

    def _consume_payload(payload: Dict[str, Any]) -> Optional[str]:
        for item in payload.get("value") or []:
            if not isinstance(item, dict):
                continue
            name = item.get("Name")
            if not name:
                continue
            gf = item.get("GeoFootprint")
            if not gf:
                continue
            try:
                geom = shape(gf)
            except Exception:
                continue
            if geom.is_empty:
                continue
            dt = _cdse_item_start_datetime(item)
            if dt is None:
                continue
            aoi = box(west, south, east, north)
            try:
                inter = aoi.intersection(geom)
                overlap_pct = (inter.area / aoi.area) * 100.0 if aoi.area > 0 else 0.0
            except Exception:
                overlap_pct = 0.0
            direction = _cdse_orbit_direction(item.get("Attributes"))
            rows.append(
                {
                    "date": dt,
                    "filename": name,
                    "fullPath": name,
                    "geometry": geom,
                    "direction": direction,
                    "overlap": float(overlap_pct),
                }
            )
        return payload.get("@odata.nextLink")

    next_url = _consume_payload(data)
    page_guard = 0
    while next_url and page_guard < 200:
        page_guard += 1
        try:
            resp = requests.get(next_url, timeout=120)
            if resp.status_code != 200:
                break
            payload = resp.json()
        except Exception:
            break
        next_url = _consume_payload(payload)

    if not rows:
        return None

    gdf = gpd.GeoDataFrame(rows, crs=CRS.from_epsg(4326), geometry="geometry")
    gdf = gdf.sort_values(by="date").reset_index(drop=True)

    sm = str(search_method or "intersect").lower().strip()
    if sm == "dist" and len(gdf) > 1:
        aoi = box(west, south, east, north)
        cx, cy = aoi.centroid.x, aoi.centroid.y

        def _d(idx: int) -> float:
            c = gdf.geometry.iloc[idx].centroid
            return float(((c.x - cx) ** 2 + (c.y - cy) ** 2) ** 0.5)

        best = min(range(len(gdf)), key=_d)
        gdf = gdf.iloc[[best]].reset_index(drop=True)

    if logger:
        logger.info(
            f"[sentinel_toolkit_lib] {col}: using CDSE OData catalogue for {yyyy}-{mm:02d} ({len(gdf)} products)"
        )
    return gdf


def _parse_time_bounds(time_bounds: Any) -> Tuple[str, str]:
    """
    Accepts ["YYYY-MM-DD ...", "YYYY-MM-DD ..."] and returns ("YYYY-MM-DD", "YYYY-MM-DD").
    """
    if not isinstance(time_bounds, (list, tuple)) or len(time_bounds) != 2:
        raise ValueError(f"TIME_BOUNDS must be a list of two date/time strings, got: {time_bounds!r}")
    start_raw, end_raw = str(time_bounds[0]), str(time_bounds[1])

    def to_date(s: str) -> str:
        # Support "YYYY-MM-DD" or "YYYY-MM-DD HH:MM:SS"
        for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                return datetime.strptime(s, fmt).date().isoformat()
            except ValueError:
                continue
        # Last resort: take first 10 chars if they look like a date
        if len(s) >= 10:
            return s[:10]
        raise ValueError(f"Unrecognized TIME_BOUNDS date format: {s!r}")

    start_date = to_date(start_raw)
    end_date = to_date(end_raw)
    return start_date, end_date


def _hls_year_segments_from_time_bounds(time_bounds: Any) -> List[Tuple[str, str, int]]:
    """
    Split TIME_BOUNDS into one (start_iso, end_iso, calendar_year) row per year touched.
    Dates are inclusive YYYY-MM-DD strings so downloads can target outdir/<YYYY>/ directly.
    """
    start_date, end_date = _parse_time_bounds(time_bounds)
    s = datetime.strptime(start_date, "%Y-%m-%d").date()
    e = datetime.strptime(end_date, "%Y-%m-%d").date()
    if s > e:
        return []
    segments: List[Tuple[str, str, int]] = []
    y = s.year
    while True:
        year_start = date(y, 1, 1)
        year_end_day = date(y, 12, 31)
        seg_lo = max(s, year_start)
        seg_hi = min(e, year_end_day)
        if seg_lo <= seg_hi:
            segments.append((seg_lo.isoformat(), seg_hi.isoformat(), y))
        if seg_hi >= e:
            break
        y += 1
    return segments


def _split_iso_date_range(start_date: str, end_date: str, chunk_days: int) -> List[Tuple[str, str]]:
    """Split [start_date, end_date] (inclusive) into windows of at most chunk_days days."""
    s = datetime.strptime(start_date, "%Y-%m-%d").date()
    e = datetime.strptime(end_date, "%Y-%m-%d").date()
    if s > e:
        return []
    if chunk_days <= 0:
        return [(start_date, end_date)]
    out: List[Tuple[str, str]] = []
    cur = s
    while cur <= e:
        chunk_end = min(cur + timedelta(days=chunk_days - 1), e)
        out.append((cur.isoformat(), chunk_end.isoformat()))
        cur = chunk_end + timedelta(days=1)
    return out


def _hls_granule_filenames(g: Any) -> List[str]:
    names: List[str] = []
    try:
        links = g.data_links() if hasattr(g, "data_links") else []
    except Exception:
        links = []
    if not links:
        try:
            links = getattr(g, "links", []) or []
        except Exception:
            links = []
    for link in links or []:
        href = None
        if isinstance(link, dict):
            href = link.get("href")
        elif isinstance(link, str):
            href = link
        if not href:
            continue
        try:
            name = Path(str(href)).name
        except Exception:
            name = str(href).rsplit("/", 1)[-1]
        if name:
            names.append(name)
    return names


def _filter_granules_existing(
    granules_list: List[Any], existing_filenames: Optional[set[str]]
) -> Tuple[List[Any], int]:
    if not existing_filenames:
        return granules_list, 0
    keep: List[Any] = []
    skipped = 0
    for g in granules_list:
        names = _hls_granule_filenames(g)
        if names and all(n in existing_filenames for n in names):
            skipped += 1
            continue
        keep.append(g)
    return keep, skipped


def _hls_search_timeout_sec() -> int:
    return max(30, int(config_store.get_int("HLS_SEARCH_TIMEOUT_SEC", 300)))


def _hls_download_timeout_sec() -> int:
    return max(60, int(config_store.get_int("HLS_DOWNLOAD_TIMEOUT_SEC", 3600)))


def _hls_window_max_retries() -> int:
    return max(1, int(config_store.get_int("HLS_WINDOW_MAX_RETRIES", 3)))


def _call_with_timeout(
    func,
    *,
    timeout_sec: int,
    label: str,
    logger: Optional[Any] = None,
):
    """Run a blocking call with a hard wall-clock timeout (best-effort cancel on expiry)."""
    if timeout_sec <= 0:
        return func()
    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(func)
        try:
            return fut.result(timeout=float(timeout_sec))
        except FuturesTimeoutError as e:
            fut.cancel()
            if logger:
                logger.warning(f"{label} timed out after {timeout_sec}s")
            raise TimeoutError(f"{label} timed out after {timeout_sec}s") from e


def _format_hls_download_failure(exc: BaseException) -> str:
    """Turn earthaccess bare Exception / chained HTTPError into an actionable message."""
    try:
        import requests

        _HTTPError = requests.HTTPError
    except ImportError:
        _HTTPError = ()  # type: ignore

    cur: Optional[BaseException] = exc
    depth = 0
    while cur is not None and depth < 12:
        depth += 1
        if _HTTPError and isinstance(cur, _HTTPError):
            resp = getattr(cur, "response", None)
            code = getattr(resp, "status_code", None) if resp is not None else None
            if code == 403:
                return (
                    "NASA HLS/ECO download failed with HTTP 403 (Forbidden). "
                    "Common causes: (1) Earthdata account lacks LP DAAC / HLS data access or required EULA not accepted "
                    "at https://urs.earthdata.nasa.gov ; (2) pre-signed download URLs expired during a long run — "
                    "reduce the date range or set HLS_DOWNLOAD_DATE_CHUNK_DAYS (default 7) so search+download happen "
                    "in smaller windows; (3) wrong credentials in ~/.netrc for machine urs.earthdata.nasa.gov . "
                    f"Underlying error: {exc!r}"
                )
            if code is not None:
                return f"NASA HLS/ECO download failed with HTTP {code}. Underlying error: {exc!r}"
        cur = cur.__cause__ or cur.__context__
    return f"HLS/ECO download failed: {exc!r}"


def download_hls(
    *,
    bounds: Any,
    time_bounds: Any,
    collection: str,
    outdir: str,
    logger: Optional[Any] = None,
    existing_filenames: Optional[set[str]] = None,
) -> HLSDownloadResult:
    """
    Download HLS granules for a bounding box and date range.

    Args:
        bounds: [[minx,miny],[maxx,maxy]]
        time_bounds: [start, end] where start/end are parseable datetimes/strings
        collection: "HLSS30" / "HLSL30" / "ECO_L2T_STARS" (passed to earthaccess as short_name)
        outdir: output directory for downloaded files
        logger: optional logger supporting .info/.warning/.error
    """
    try:
        import earthaccess  # type: ignore
    except Exception as e:
        raise RuntimeError(
            "earthaccess is required for HLS downloads but is not installed in this environment"
        ) from e

    bbox = _parse_bbox(bounds)
    start_date, end_date = _parse_time_bounds(time_bounds)
    out_path = Path(outdir)
    out_path.mkdir(parents=True, exist_ok=True)

    if logger:
        logger.info(f"HLS download: collection={collection} bbox={bbox} dates=({start_date},{end_date}) outdir={outdir}")

    # Non-interactive auth via ~/.netrc
    auth = earthaccess.login(strategy="netrc", persist=False)
    if auth is None:
        raise RuntimeError("earthaccess login failed (netrc). Ensure /root/.netrc is mounted with NASA Earthdata creds.")

    # Split the requested range into smaller windows so each batch does search → download soon after,
    # reducing HTTP 403s from expired LP DAAC / CloudFront pre-signed URLs on long runs.
    chunk_days = max(0, int(config_store.get_int("HLS_DOWNLOAD_DATE_CHUNK_DAYS", 7)))
    windows = _split_iso_date_range(start_date, end_date, chunk_days)
    if not windows:
        return HLSDownloadResult(
            outdir=str(out_path),
            collection=collection,
            time_bounds=(start_date, end_date),
            bbox=bbox,
            granules_found=0,
            files_downloaded=0,
            downloaded_files=[],
        )

    if logger and len(windows) > 1:
        logger.info(
            f"HLS date chunking: {len(windows)} windows (HLS_DOWNLOAD_DATE_CHUNK_DAYS={chunk_days}) "
            "so downloads use fresh NASA links."
        )

    downloaded_files: List[str] = []
    granules_to_download = 0
    total_skipped_existing = 0
    hls_collection_version = str(
        config_store.get_str("HLS_COLLECTION_VERSION", "2.0")
    ).strip()
    use_version = bool(hls_collection_version)
    if logger and use_version:
        logger.info(f"HLS search uses collection version={hls_collection_version}")

    search_timeout = _hls_search_timeout_sec()
    download_timeout = _hls_download_timeout_sec()
    max_retries = _hls_window_max_retries()

    def _search_window(w_start: str, w_end: str):
        earthaccess.login(strategy="netrc", persist=False)

        def _do_search():
            try:
                if use_version:
                    return earthaccess.search_data(
                        short_name=collection,
                        version=hls_collection_version,
                        temporal=(w_start, w_end),
                        bounding_box=bbox,
                    )
                return earthaccess.search_data(
                    short_name=collection,
                    temporal=(w_start, w_end),
                    bounding_box=bbox,
                )
            except TypeError:
                if logger and use_version:
                    logger.warning(
                        "earthaccess.search_data does not accept version=... in this runtime; "
                        "retrying without explicit collection version filter."
                    )
                return earthaccess.search_data(
                    short_name=collection,
                    temporal=(w_start, w_end),
                    bounding_box=bbox,
                )

        return _call_with_timeout(
            _do_search,
            timeout_sec=search_timeout,
            label=f"HLS CMR search ({w_start} .. {w_end})",
            logger=logger,
        )

    for wi, (w_start, w_end) in enumerate(windows):
        if logger:
            logger.info(f"HLS window {wi + 1}/{len(windows)}: {w_start} .. {w_end}")

        granules_list: List[Any] = []
        last_search_err: Optional[BaseException] = None
        for attempt in range(1, max_retries + 1):
            try:
                if logger:
                    logger.info(
                        f"HLS searching NASA CMR for window {wi + 1}/{len(windows)} "
                        f"(attempt {attempt}/{max_retries}, timeout={search_timeout}s)"
                    )
                granules = _search_window(w_start, w_end)
                granules_list = list(granules) if not isinstance(granules, list) else granules
                last_search_err = None
                break
            except (TimeoutError, OSError) as e:
                last_search_err = e
                if logger:
                    logger.warning(
                        f"HLS search failed for window {w_start} .. {w_end} "
                        f"(attempt {attempt}/{max_retries}): {e}"
                    )
                if attempt < max_retries:
                    time.sleep(min(30, 5 * attempt))
        if last_search_err is not None:
            raise RuntimeError(
                f"HLS CMR search failed for window {w_start} .. {w_end} after {max_retries} attempts: "
                f"{last_search_err!r}. "
                "NASA Earthdata may be slow or unreachable; retry later or lower HLS_SEARCH_TIMEOUT_SEC / "
                "HLS_DOWNLOAD_DATE_CHUNK_DAYS."
            ) from last_search_err

        if logger:
            logger.info(f"HLS search returned {len(granules_list)} granules in this window")

        granules_list, skipped = _filter_granules_existing(granules_list, existing_filenames)
        total_skipped_existing += skipped
        if not granules_list:
            continue

        granules_to_download += len(granules_list)
        last_dl_err: Optional[BaseException] = None
        batch = None
        for attempt in range(1, max_retries + 1):
            try:
                if logger:
                    logger.info(
                        f"HLS downloading {len(granules_list)} granule(s) for window {wi + 1}/{len(windows)} "
                        f"(attempt {attempt}/{max_retries}, timeout={download_timeout}s)"
                    )

                def _do_download():
                    earthaccess.login(strategy="netrc", persist=False)
                    return earthaccess.download(granules_list, str(out_path))

                batch = _call_with_timeout(
                    _do_download,
                    timeout_sec=download_timeout,
                    label=f"HLS download ({w_start} .. {w_end})",
                    logger=logger,
                )
                last_dl_err = None
                break
            except (TimeoutError, OSError) as e:
                last_dl_err = e
                if logger:
                    logger.warning(
                        f"HLS download failed for window {w_start} .. {w_end} "
                        f"(attempt {attempt}/{max_retries}): {e}"
                    )
                if attempt < max_retries:
                    time.sleep(min(60, 10 * attempt))
            except Exception as e:
                raise RuntimeError(_format_hls_download_failure(e)) from e
        if last_dl_err is not None:
            raise RuntimeError(
                f"HLS download failed for window {w_start} .. {w_end} after {max_retries} attempts: "
                f"{last_dl_err!r}"
            ) from last_dl_err
        if batch:
            downloaded_files.extend(str(p) for p in batch)

    if total_skipped_existing and logger:
        logger.info(f"HLS skip: {total_skipped_existing} granules already present in storage/DB")

    if logger:
        logger.info(f"HLS downloaded {len(downloaded_files)} files into {outdir}")

    return HLSDownloadResult(
        outdir=str(out_path),
        collection=collection,
        time_bounds=(start_date, end_date),
        bbox=bbox,
        granules_found=granules_to_download,
        files_downloaded=len(downloaded_files),
        downloaded_files=downloaded_files,
    )


def _normalize_collections(collection: Any) -> List[str]:
    """
    Normalize collection config to a list of strings.
    Supports aliases:
      - HLS / HLS_ALL / ALL -> HLSS30 + HLSL30
    """
    if isinstance(collection, (list, tuple, set)):
        cols = [str(c).upper() for c in collection]
    else:
        cols = [str(collection).upper()]

    normalized: List[str] = []
    for c in cols:
        if c in ("HLS", "HLS_ALL", "ALL", "HLSBOTH", "HLS_BOTH"):
            normalized.extend(["HLSS30", "HLSL30"])
        else:
            normalized.append(c)

    # De-dupe while keeping order
    seen = set()
    out: List[str] = []
    for c in normalized:
        if c not in seen:
            out.append(c)
            seen.add(c)
    return out


def _organize_by_year(downloaded_files: List[str], outdir_base: Path) -> List[str]:
    """
    Ensure files are placed under: outdir_base/<YYYY>/filename.tif
    We infer YYYY from HLS filename convention: HLS.<S30|L30>....<YYYYDDDThhmmss>....
    If parsing fails, keep file at base.
    """
    moved: List[str] = []
    outdir_base.mkdir(parents=True, exist_ok=True)
    for p in downloaded_files:
        src = Path(p)
        if not src.exists():
            continue
        name = src.name
        parts = name.split(".")
        year = None
        if len(parts) >= 4 and len(parts[3]) >= 4 and parts[3][:4].isdigit():
            year = parts[3][:4]
        if year is None:
            moved.append(str(src))
            continue
        dest_dir = outdir_base / year
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / name
        if dest.exists():
            moved.append(str(dest))
            continue
        try:
            src.replace(dest)
            moved.append(str(dest))
        except Exception:
            # If cross-device move fails, fall back to copy+unlink
            try:
                import shutil
                shutil.copy2(src, dest)
                src.unlink(missing_ok=True)  # py3.10 supports missing_ok
                moved.append(str(dest))
            except Exception:
                moved.append(str(src))
    return moved


def download_collections(
    *,
    bounds: Any,
    time_bounds: Any,
    collection: Any,
    outdir_base: str = "/app/data/intermediary/sentinel_downloads",
    option: str = "fetch",
    search_method: str = "intersect",
    overlap: float = 10.0,
    skip_existing: bool = True,
    logger: Optional[Any] = None,
    db_session: Optional[Any] = None,
    job_id: Optional[int] = None,
    process_entries: Optional[Any] = None,
    parallel_collections: int = 2,
) -> CollectionDownloadResult:
    """
    - Supports HLS collections via earthaccess: HLSS30, HLSL30, ECO_L2T_STARS (+ aliases HLS/ALL).
    - Supports Sentinel Toolkit-backed collections: S1, S2 (via `SentinelToolkitService` + `sentinel_toolkit_lib`).
    - Stores everything under one base directory: outdir_base
      - HLS/ECO products are stored under: outdir_base/<hlss30|hlsl30|eco>/<YYYY>/
      - Sentinel products are stored under: outdir_base/<s1|s2>/<YYYY>/
    - `parallel_collections` controls how many collections are downloaded concurrently. Setting it to
      anything greater than 1 spins up that many threads (bounded by the number of requested collections),
      each opening its own short-lived DB session so we avoid threading issues with SQLAlchemy.
    """
    parallel_collections = max(1, int(parallel_collections or 1))
    collections = _normalize_collections(collection)
    out_base = Path(outdir_base)
    out_base.mkdir(parents=True, exist_ok=True)

    results_by_collection: Dict[str, Dict[str, Any]] = {}
    all_files: List[str] = []
    total_granules = 0
    total_files = 0

    def _collection_dir_name(col: str) -> str:
        c = str(col).upper()
        if c == "HLSS30":
            return "hlss30"
        if c == "HLSL30":
            return "hlsl30"
        if c == "ECO_L2T_STARS":
            return "eco"
        if c == "S1":
            return "s1"
        if c == "S2":
            return "s2"
        return c.lower()

    def _download_single_collection(
        col: str,
        local_db_session: Optional[Any],
    ) -> Tuple[str, Dict[str, Any], List[str], int, int]:
        from app.database import SessionLocal

        session = local_db_session
        owns_session = False
        if session is None and SessionLocal is not None:
            session = SessionLocal()
            owns_session = True

        try:
            if col in ("HLSS30", "HLSL30", "ECO_L2T_STARS"):
                target_root = out_base / _collection_dir_name(col)
                target_root.mkdir(parents=True, exist_ok=True)
                existing_filenames: set[str] = set()
                existing_files: List[str] = []

                if session is not None:
                    try:
                        from app.database import ImageryFile

                        rows = (
                            session.query(ImageryFile.filename, ImageryFile.path)
                            .filter(ImageryFile.collection == col)
                            .all()
                        )
                        for (fname, path) in rows:
                            if fname:
                                existing_filenames.add(str(fname))
                            if path and Path(str(path)).exists():
                                existing_files.append(str(path))
                    except Exception:
                        pass

                try:
                    for p in target_root.rglob("*.tif"):
                        existing_filenames.add(p.name)
                        existing_files.append(str(p))
                except Exception:
                    pass

                # NOTE:
                # Do NOT short-circuit the whole collection just because some files already exist.
                # We still need to search the requested time range and download missing granules
                # (e.g. user extends Jan-Feb to Mar-Apr). Per-granule skipping is handled by
                # _filter_granules_existing(existing_filenames) downstream.
                if skip_existing and existing_files and logger:
                    logger.info(
                        f"HLS existing cache for {col}: found {len(existing_files)} local/DB files; "
                        "will still search requested time range and skip duplicates per granule."
                    )

                year_segments = _hls_year_segments_from_time_bounds(time_bounds)
                if not year_segments:
                    entry = {
                        "outdir": str(target_root),
                        "granules_found": 0,
                        "files_downloaded": 0,
                        "downloaded_files": [],
                        "time_bounds": list(time_bounds) if time_bounds else [],
                        "bbox": list(bounds) if isinstance(bounds, (list, tuple)) else [],
                    }
                    return col, entry, [], 0, 0

                all_downloaded: List[str] = []
                total_granules = 0
                total_files_dl = 0
                for seg_start, seg_end, y in year_segments:
                    year_dir = target_root / str(y)
                    year_dir.mkdir(parents=True, exist_ok=True)
                    res = download_hls(
                        bounds=bounds,
                        time_bounds=[seg_start, seg_end],
                        collection=col,
                        outdir=str(year_dir),
                        logger=logger,
                        existing_filenames=existing_filenames or None,
                    )
                    total_granules += int(res.granules_found or 0)
                    total_files_dl += int(res.files_downloaded or 0)
                    all_downloaded.extend(res.downloaded_files or [])

                organized = _organize_by_year(all_downloaded, target_root)

                full_start, full_end = _parse_time_bounds(time_bounds)
                entry = {
                    "outdir": str(target_root),
                    "granules_found": total_granules,
                    "files_downloaded": total_files_dl,
                    "downloaded_files": organized,
                    "time_bounds": list(time_bounds) if isinstance(time_bounds, (list, tuple)) else [full_start, full_end],
                    "bbox": list(_parse_bbox(bounds)),
                }
                if logger:
                    logger.info(
                        f"[step1] collection={col} new_files_downloaded={int(total_files_dl or 0)} "
                        f"granules_found={int(total_granules or 0)} outdir={target_root}"
                    )

                if session is not None:
                    try:
                        from app.database import ImageryFile

                        for p in organized:
                            fp = Path(str(p))
                            if not fp.exists():
                                continue
                            fname = fp.name
                            existing = (
                                session.query(ImageryFile)
                                .filter(ImageryFile.collection == col, ImageryFile.filename == fname)
                                .first()
                            )
                            if existing is None:
                                session.add(
                                    ImageryFile(
                                        job_id=int(job_id) if job_id is not None else None,
                                        collection=col,
                                        filename=fname,
                                        path=str(fp),
                                        size_bytes=int(fp.stat().st_size),
                                        status="downloaded",
                                        extra={"source": "earthaccess"},
                                    )
                                )
                        session.commit()
                    except Exception:
                        try:
                            session.rollback()
                        except Exception:
                            pass

                return col, entry, organized, int(total_granules or 0), int(total_files_dl or 0)

            if col in ("S1", "S2"):
                opt_norm = str(option).lower().strip()
                if not time_bounds and opt_norm != "process":
                    raise ValueError("TIME_BOUNDS is required for S1/S2 downloads")

                svc = SentinelToolkitService(
                    outdir_base=str(out_base),
                    search_method=search_method,
                    overlap=float(overlap),
                    logger=logger,
                )
                selected_entries = None
                if process_entries:
                    if isinstance(process_entries, dict):
                        selected_entries = (
                            process_entries.get(col)
                            or process_entries.get(str(col).lower())
                            or process_entries.get(str(col).upper())
                        )
                    elif isinstance(process_entries, list):
                        selected_entries = process_entries
                res = svc.run(
                    collection=col,
                    bounds=bounds,
                    time_bounds=time_bounds,
                    option=option,
                    db_session=session,
                    job_id=job_id,
                    process_entries=selected_entries,
                )
                entry = {
                    "outdir": res.outdir,
                    "years": res.years,
                    "months": res.months,
                    "option": res.option,
                    "files_downloaded": len(res.files),
                    "details": res.details,
                    "downloaded_files": res.files,
                    "downloaded_entries": list(res.downloaded_entries or []),
                }
                return col, entry, res.files, 0, len(res.files)

            raise RuntimeError(
                f"Unsupported collection '{col}'. "
                "This revamp routes Step 1 through app/services/hls_download.py. "
                "Supported: HLSS30, HLSL30, HLS/ALL (alias), ECO_L2T_STARS, S1, S2."
            )
        finally:
            if owns_session and session is not None:
                session.close()

    def _merge_result(
        col_name: str,
        entry: Dict[str, Any],
        files: List[str],
        granules: int,
        files_count: int,
    ) -> None:
        nonlocal total_granules, total_files
        results_by_collection[col_name] = entry
        all_files.extend(files)
        total_granules += granules
        total_files += files_count

    use_parallel = parallel_collections > 1 and len(collections) > 1
    if use_parallel:
        max_workers = min(parallel_collections, len(collections))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                executor.submit(_download_single_collection, col, None): col for col in collections
            }
            for fut in as_completed(futures):
                col_name, entry, files, granules, files_count = fut.result()
                _merge_result(col_name, entry, files, granules, files_count)
    else:
        for col in collections:
            col_name, entry, files, granules, files_count = _download_single_collection(
                col, db_session
            )
            _merge_result(col_name, entry, files, granules, files_count)

    return CollectionDownloadResult(
        outdir_base=str(out_base),
        collections=collections,
        results_by_collection=results_by_collection,
        downloaded_files=all_files,
        granules_found=total_granules,
        files_downloaded=total_files,
    )


def self_check_step1(
    *,
    outdir_base: str = "/app/data/intermediary/sentinel_downloads",
) -> Dict[str, Any]:
    """
    Lightweight readiness check for Step 1 downloads.

    This endpoint intentionally avoids network calls (no auth/login/search).
    It verifies:
    - The output directory exists and is writable
    - HLS dependency (`earthaccess`) is importable
    - Sentinel toolkit vendored library is importable
    - SNAP GPT path (GPT_EXE) is present and exists on disk (best-effort)
    """
    checks: Dict[str, Any] = {"ok": True, "checks": {}}

    # Output dir writability
    out_path = Path(outdir_base)
    try:
        out_path.mkdir(parents=True, exist_ok=True)
        probe = out_path / f".selfcheck_write_{uuid.uuid4().hex}"
        probe.write_text("ok")
        probe.unlink(missing_ok=True)
        checks["checks"]["outdir_writable"] = {"ok": True, "path": str(out_path)}
    except Exception as e:
        checks["ok"] = False
        checks["checks"]["outdir_writable"] = {"ok": False, "path": str(out_path), "error": str(e)}

    # HLS dependency
    try:
        import earthaccess  # type: ignore

        checks["checks"]["earthaccess_import"] = {"ok": True, "version": getattr(earthaccess, "__version__", None)}
    except Exception as e:
        checks["ok"] = False
        checks["checks"]["earthaccess_import"] = {"ok": False, "error": str(e)}

    # netrc presence (earthaccess uses it)
    netrc_path = Path("/root/.netrc")
    checks["checks"]["netrc_present"] = {"ok": netrc_path.exists(), "path": str(netrc_path)}
    if not netrc_path.exists():
        # Not necessarily fatal for S1/S2, but fatal for HLS/ECO.
        checks["ok"] = False

    try:
        from app.services import sentinel_toolkit_lib as _stk  # noqa: F401

        checks["checks"]["sentinel_toolkit_lib_import"] = {"ok": True, "path": str(Path(_stk.__file__ or "").resolve())}
    except Exception as e:
        checks["ok"] = False
        checks["checks"]["sentinel_toolkit_lib_import"] = {"ok": False, "error": str(e)}

    # SNAP GPT (used by S1/S2 processing)
    gpt_exe = config_store.get_str("GPT_EXE", "")
    checks["checks"]["gpt_exe"] = {"value": gpt_exe, "exists": bool(gpt_exe and Path(gpt_exe).exists())}

    return checks
