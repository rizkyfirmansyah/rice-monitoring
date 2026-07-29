"""
Time-series aware rice phenology classification package.

Public API is backward compatible: ``run_phenology_classification`` delegates to
the phenology engine while preserving legacy output paths and keys.
"""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path
from typing import Any, Dict, Optional
import warnings

import pandas as pd

from .constants import PHENOLOGY_CLASSES, PHENOLOGY_CLASS_NAMES
from .classifier import PhenologyThresholds, predict_combined_rules
from .engine import run_phenology_engine

warnings.filterwarnings("ignore", category=FutureWarning)
pd.set_option("display.max_columns", 200)

_SELF_LOGGER_NAME = "rice_mapper_lib.phenology"

__all__ = [
    "PHENOLOGY_CLASSES",
    "PHENOLOGY_CLASS_NAMES",
    "PhenologyThresholds",
    "predict_combined_rules",
    "run_phenology_classification",
    "run_phenology_engine",
]


def _get_self_logger() -> logging.Logger:
    logger = logging.getLogger(_SELF_LOGGER_NAME)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
        )
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    return logger


def _normalize_aoi_slug(raw: Optional[str]) -> str:
    txt = str(raw or "").strip()
    if not txt:
        return ""
    first = txt.split(",")[0].strip()
    return first.replace(" ", "") if first else ""


def _resolve_default_aoi_slug() -> str:
    env_candidates = [
        os.environ.get("AOI_SLUG"),
        os.environ.get("BALI_AOI_NAMES"),
    ]
    for cand in env_candidates:
        parsed = _normalize_aoi_slug(cand)
        if parsed:
            return parsed

    try:
        from app.services import config_store

        cfg_candidates = [
            config_store.get_str("AOI_SLUG", ""),
            config_store.get_str("BALI_AOI_NAMES", ""),
        ]
        for cand in cfg_candidates:
            parsed = _normalize_aoi_slug(cand)
            if parsed:
                return parsed
    except Exception:
        pass

    return "Tabanan"


def run_phenology_classification(
    *,
    step3_rice_extent_tif: str | Path,
    s1_ts_shards_dir: str | Path,
    s2_ndvi_parquet: str | Path,
    s2_lswi_parquet: str | Path,
    out_dir: str | Path,
    aoi_slug: str = "Tabanan",
    composite_days: int = 30,
    composite_agg: str = "median",
    thresholds: Optional[PhenologyThresholds] = None,
    logger: Optional[Any] = None,
    template_tif: Optional[str | Path] = None,
    pairs_index_csv: Optional[str | Path] = None,
    hls_merged_dir: Optional[str | Path] = None,
    ndvi_cog_path: Optional[str | Path] = None,
    data_year: Optional[int] = None,
    use_xgboost: bool = True,
    retrain_xgb: bool = False,
    optical_source: str = "auto",
    optical_sensor: Optional[str] = None,
    s2_scenes_dir: Optional[str | Path] = None,
) -> Dict[str, Any]:
    """Run the time-series phenology engine (replaces collapsed rule-only pipeline)."""
    log = logger or _get_self_logger()
    return run_phenology_engine(
        step3_rice_extent_tif=step3_rice_extent_tif,
        s1_ts_shards_dir=s1_ts_shards_dir,
        s2_ndvi_parquet=s2_ndvi_parquet,
        s2_lswi_parquet=s2_lswi_parquet,
        out_dir=out_dir,
        aoi_slug=aoi_slug,
        composite_days=composite_days,
        composite_agg=composite_agg,
        thresholds=thresholds,
        template_tif=template_tif,
        pairs_index_csv=pairs_index_csv,
        hls_merged_dir=hls_merged_dir,
        ndvi_cog_path=ndvi_cog_path,
        data_year=data_year,
        use_xgboost=use_xgboost,
        retrain_xgb=retrain_xgb,
        optical_source=optical_source,
        optical_sensor=optical_sensor,
        s2_scenes_dir=s2_scenes_dir,
        logger=log,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Run time-series rice phenology engine from Step-3 outputs"
    )
    parser.add_argument(
        "--aoi",
        type=str,
        default=None,
        help="AOI slug/name (optional). Defaults to AOI_SLUG/BALI_AOI_NAMES from config/env.",
    )
    parser.add_argument("--no-xgb", action="store_true", help="Disable XGBoost; use rules only")
    parser.add_argument("--retrain-xgb", action="store_true", help="Force retrain phenology XGBoost model")
    args = parser.parse_args()

    logger = _get_self_logger()
    data_base = Path("/app/data")
    aoi_slug = _normalize_aoi_slug(args.aoi) or _resolve_default_aoi_slug()
    logger.info("Resolved AOI for phenology run: %s", aoi_slug)
    result = run_phenology_classification(
        step3_rice_extent_tif=data_base / "results" / "inference" / f"{aoi_slug}_class_xgb.tif",
        s1_ts_shards_dir=data_base / "results" / f"{aoi_slug}_ts_12d_sg_shards",
        s2_ndvi_parquet=data_base / "intermediary" / "ndvi" / f"{aoi_slug}_ndvi.parquet",
        s2_lswi_parquet=data_base / "intermediary" / "lswi" / f"{aoi_slug}_lswi.parquet",
        out_dir=data_base / "results" / "phenology",
        aoi_slug=aoi_slug,
        composite_days=30,
        composite_agg="median",
        thresholds=PhenologyThresholds(),
        template_tif=data_base / "boundaries" / "bali_10m_template.tif",
        pairs_index_csv=data_base / "reference" / f"pairs_index_{aoi_slug}.csv",
        use_xgboost=not args.no_xgb,
        retrain_xgb=args.retrain_xgb,
        logger=logger,
    )
    logger.info("Saved profiles: %s", result.get("out_phenology_profiles"))
    logger.info("Saved classification: %s", result.get("out_classification"))
    logger.info("Saved timeseries GPKG: %s", result.get("out_timeseries_gpkg"))
    logger.info("Saved raster: %s", result["out_phenology_tif"])
