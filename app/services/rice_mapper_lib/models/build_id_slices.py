from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional
import logging

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.dataset as ds
import pyarrow.parquet as pq

from .paths import RiceMapperPaths
from app.services import config_store

std_logger = logging.getLogger(__name__)


def build_id_slices(
    *,
    paths: RiceMapperPaths,
    in_parquet: Optional[str] = None,
    slice_dir: Optional[str] = None,
    num_slices: int = 90,
    skip_if_exists: bool = True,
    logger: Optional[Any] = None,
) -> Dict[str, Any]:
    """    
    Scans the per-pair Parquet dataset for unique pixel_id values and splits them
    into NUM_SLICES approximately equal parts.
    
    This is a prerequisite step that must run before timeseries processing.
    
    Args:
        paths: RiceMapperPaths instance for path resolution
        in_parquet: Optional path to S1 pixels dataset (defaults to s1_pixels_<AOI>_ds)
        slice_dir: Optional output directory for slices (defaults to id_slices_<AOI>)
        num_slices: Number of slices to create (default: 90)
        logger: Optional logger instance
    
    Returns:
        Dict with keys: "slice_dir", "num_slices", "total_ids", "slices_created"
    
    Raises:
        FileNotFoundError: If the input S1 pixels dataset doesn't exist
        ValueError: If no pixel_id values are found in the dataset
    """
    log = logger or std_logger
    paths.ensure_dirs()
    aoi_name = paths.aoi_slug
    
    # Resolve input dataset path
    in_parquet_p = (
        Path(in_parquet)
        if in_parquet
        else Path(config_store.get_str("BALI_PIXELS_DATASET", ""))
        or (paths.results_dir / f"s1_pixels_{aoi_name}_ds")
    )
    if not str(in_parquet_p) or str(in_parquet_p).strip() in (".", "./"):
        in_parquet_p = paths.results_dir / f"s1_pixels_{aoi_name}_ds"
    
    # Resolve output slice directory
    slice_dir_p = (
        Path(slice_dir)
        if slice_dir
        else Path(config_store.get_str("BALI_ID_SLICE_DIR", ""))
        or (paths.results_dir / f"id_slices_{aoi_name}")
    )
    if not str(slice_dir_p):
        slice_dir_p = paths.results_dir / f"id_slices_{aoi_name}"
    
    slice_dir_p.mkdir(parents=True, exist_ok=True)

    if bool(skip_if_exists):
        existing = sorted(slice_dir_p.glob("slice_*.parquet"))
        if len(existing) == int(num_slices):
            log.info(
                f"[rice_mapper_lib] build_id_slices: existing {len(existing)} slice files found in {slice_dir_p}; "
                "skipping rebuild."
            )
            return {
                "slice_dir": str(slice_dir_p),
                "num_slices": int(num_slices),
                "total_ids": None,
                "slices_created": len(existing),
                "input_dataset": str(in_parquet_p),
                "skipped": True,
            }
    
    # Validate input dataset exists
    if not in_parquet_p.exists():
        raise FileNotFoundError(
            f"S1 pixels dataset not found: {in_parquet_p}\n"
            "This dataset should be created by Step 2 (RS Preprocessing) or a pairs extraction step.\n"
            "The dataset should be a Parquet dataset directory containing files with 'pixel_id' column."
        )
    
    log.info(f"[rice_mapper_lib] build_id_slices: Scanning unique pixel_id from {in_parquet_p} (AOI={aoi_name})...")
    
    try:
        # Open the parquet dataset
        dset = ds.dataset(str(in_parquet_p), format="parquet")
        
        # Check if pixel_id column exists
        schema = dset.schema
        if "pixel_id" not in schema.names:
            raise ValueError(
                f"Input dataset {in_parquet_p} does not contain 'pixel_id' column. "
                f"Available columns: {schema.names}"
            )
        
        # Extract unique pixel_ids
        pid_col = dset.to_table(columns=["pixel_id"]).column("pixel_id").combine_chunks()
        pid_unique = pc.unique(pid_col)
        n_ids = len(pid_unique)
        
        if n_ids == 0:
            raise ValueError(
                f"No pixel_id values found in input parquet dataset: {in_parquet_p}\n"
                "This may indicate that Step 2 (RS Preprocessing) did not generate the expected pixel data."
            )
        
        log.info(f"[rice_mapper_lib] build_id_slices: Found {n_ids} unique pixel_ids. Creating {num_slices} slices...")
        
        # Split into approximately equal slices
        base = n_ids // num_slices
        extra = n_ids % num_slices
        
        offset = 0
        slices_created = 0
        for i in range(num_slices):
            size = base + (1 if i < extra else 0)
            if size > 0:
                sl = pid_unique.slice(offset, size)
            else:
                sl = pa.array([], type=pa.int64())
            offset += size
            
            path = slice_dir_p / f"slice_{i:04d}.parquet"
            pq.write_table(pa.table({"pixel_id": sl}), str(path))
            slices_created += 1
            if logger:
                log.debug(f"  slice {i:04d}: {size} ids -> {path}")
        
        log.info(
            f"[rice_mapper_lib] build_id_slices: Done. Created {slices_created} slice files "
            f"in {slice_dir_p} (total_ids={n_ids})"
        )
        
        return {
            "slice_dir": str(slice_dir_p),
            "num_slices": num_slices,
            "total_ids": n_ids,
            "slices_created": slices_created,
            "input_dataset": str(in_parquet_p),
        }
        
    except Exception as e:
        log.error(f"[rice_mapper_lib] build_id_slices: Failed to process {in_parquet_p}: {e}")
        raise


