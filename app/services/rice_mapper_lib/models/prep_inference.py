"""
Prep inference orchestrator: runs DEM, NDVI, and LSWI regrid for the chosen AOI.

Mirrors wri-rice-mapper prepInference.sh:
- main_DEM.py --inference  → boundaries/dem/{AOI}_elev_slope.parquet
- main_ndvi.py --inference → ndvi/{AOI}_ndvi.parquet
- main_lswi.py --inference → lswi/{AOI}_lswi.parquet

This module delegates to prep_dem, prep_ndvi, and prep_lswi. It also supports
invoking external main_ndvi.py / main_lswi.py when scripts exist.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from .paths import RiceMapperPaths
from .prep_dem import run_dem_prep_inference
from .prep_ndvi import run_ndvi_prep_inference
from .prep_lswi import run_lswi_prep_inference
from app.services import config_store

std_logger = logging.getLogger(__name__)


DATA_YEAR_KEY = "DATA_YEAR"


def run_prep_inference(
    *,
    paths: RiceMapperPaths,
    run_dem: bool = True,
    run_ndvi: bool = False,
    run_lswi: bool = False,
    run_ndvi_script: bool = False,
    run_lswi_script: bool = False,
    script_base_dir: Optional[str] = None,
    data_year: Optional[int] = None,
    frequency_days: Optional[int] = None,
    optical_source: Optional[str] = None,
    ndvi_tif: Optional[str] = None,
    lswi_tif: Optional[str] = None,
    logger: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Run full prep inference step (equivalent to prepInference.sh).

    In-process (delegates to prep_dem, prep_ndvi, prep_lswi):
    - run_dem: DEM regrid + slope + AOI parquet (default True).
    - run_ndvi: NDVI stack regrid + AOI parquet (equivalent to main_ndvi.py --inference).
    - run_lswi: LSWI stack regrid + AOI parquet (equivalent to main_lswi.py --inference).

    External scripts (when scripts exist under script_base_dir):
    - run_ndvi_script: run main_ndvi.py with --inference.
    - run_lswi_script: run main_lswi.py with --inference.

    Args:
        frequency_days: Composite cadence (days) forwarded to prep_ndvi / prep_lswi.
            Caller should pass the resolved step_cfg.frequency so the temporal-window
            stack matches the mosaic-imageries layout produced by Step 2. When None,
            the prep modules fall back to the VALID_VALUES_FREQUENCY env value.

    Returns:
        Dict with keys: dem, ndvi, lswi (each result or None), ndvi_ok, lswi_ok (for script runs).
    """
    from .optical_source import resolve_optical_stack_paths

    log = logger or std_logger
    base = script_base_dir or str(paths.base_dir)
    year = data_year or config_store.get_int(DATA_YEAR_KEY, 2024)
    results: Dict[str, Any] = {"dem": None, "ndvi": None, "lswi": None, "ndvi_ok": False, "lswi_ok": False}

    ndvi_stack, lswi_stack, sensor_label = resolve_optical_stack_paths(
        paths, year=int(year), optical_source=optical_source
    )
    ndvi_input = ndvi_tif or str(ndvi_stack)
    lswi_input = lswi_tif or str(lswi_stack)
    results["optical_sensor"] = sensor_label
    results["ndvi_stack"] = ndvi_input
    results["lswi_stack"] = lswi_input

    if run_dem:
        results["dem"] = run_dem_prep_inference(paths=paths, logger=log)

    if run_ndvi:
        results["ndvi"] = run_ndvi_prep_inference(
            paths=paths,
            ndvi_tif=ndvi_input,
            data_year=year,
            frequency_days=frequency_days,
            logger=log,
        )

    if run_lswi:
        results["lswi"] = run_lswi_prep_inference(
            paths=paths,
            lswi_tif=lswi_input,
            data_year=year,
            frequency_days=frequency_days,
            logger=log,
        )

    if run_ndvi_script:
        main_ndvi = Path(base) / "main_ndvi.py"
        if main_ndvi.exists():
            import runpy
            import sys
            aoi = ",".join(paths.aoi_names or [paths.aoi_slug])
            orig_argv = sys.argv
            try:
                sys.argv = [str(main_ndvi), "--aoi", aoi, "--year", str(year), "--inference"]
                runpy.run_path(str(main_ndvi), run_name="__main__")
                results["ndvi_ok"] = True
            except SystemExit as e:
                results["ndvi_ok"] = getattr(e, "code", 1) == 0
            finally:
                sys.argv = orig_argv
        else:
            log.warning(f"[rice_mapper_lib] prep_inference: main_ndvi.py not found at {main_ndvi}")

    if run_lswi_script:
        main_lswi = Path(base) / "main_lswi.py"
        if main_lswi.exists():
            import runpy
            import sys
            aoi = ",".join(paths.aoi_names or [paths.aoi_slug])
            orig_argv = sys.argv
            try:
                sys.argv = [str(main_lswi), "--aoi", aoi, "--year", str(year), "--inference"]
                runpy.run_path(str(main_lswi), run_name="__main__")
                results["lswi_ok"] = True
            except SystemExit as e:
                results["lswi_ok"] = getattr(e, "code", 1) == 0
            finally:
                sys.argv = orig_argv
        else:
            log.warning(f"[rice_mapper_lib] prep_inference: main_lswi.py not found at {main_lswi}")

    return results


# Re-export for backward compatibility and single entry point
__all__ = [
    "run_dem_prep_inference",
    "run_ndvi_prep_inference",
    "run_lswi_prep_inference",
    "run_prep_inference",
]
