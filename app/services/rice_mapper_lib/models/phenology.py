from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime
import logging
import os
from pathlib import Path
import time
import gc
from typing import Any, Dict, Optional
import warnings

import numpy as np
import pandas as pd
import rasterio

warnings.filterwarnings("ignore", category=FutureWarning)
pd.set_option("display.max_columns", 200)

PHENOLOGY_CLASSES = {
    0: "non-rice or nodata",
    1: "flooded",
    2: "vegetative",
    3: "generative",
    4: "harvest",
    5: "fallow",
}

_SELF_LOGGER_NAME = "rice_mapper_lib.phenology"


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


@dataclass(frozen=True)
class PhenologyThresholds:
    # Flooded baseline (kept from original script)
    flooded_ndvi_last_max: float = 0.40
    flooded_lswi_last_min: float = 0.10
    flooded_vh_last_max: float = -15.0

    # Vegetative (L186-L188)
    vegetative_ndvi_last_min: float = 0.40
    vegetative_ndvi_last_max: float = 0.72
    vegetative_ndvi_amp_min: float = 0.12
    vegetative_vh_amp_min: float = 0.90

    # Generative (L194-L196)
    generative_ndvi_max_min: float = 0.72
    generative_ndvi_last_min: float = 0.62
    generative_lswi_mean_min: float = 0.00
    generative_vh_last_min: float = -13.5

    # Harvest (L203-L206)
    harvest_ndvi_max_min: float = 0.65
    harvest_ndvi_last_max: float = 0.55
    harvest_ndvi_amp_min: float = 0.18
    harvest_vvvh_last_min: float = 3.0
    harvest_vvvh_amp_min: float = 0.8
    harvest_vh_drop_min: float = 0.8

    # Fallow (L212-L216)
    fallow_ndvi_last_max: float = 0.35
    fallow_lswi_last_max: float = 0.05
    fallow_vh_last_max: float = -14.5
    fallow_vvvh_last_max: float = 2.2


def _read_s2_parquet_to_long(parquet_path: Path, value_name: str) -> pd.DataFrame:
    """Supports long (pixel_id,date,val) and wide (pixel_id,val_b*) formats."""
    p = Path(parquet_path)
    if not p.exists():
        return pd.DataFrame(columns=["pixel_id", "date", value_name, "t_index"])

    df = pd.read_parquet(p)
    if df.empty:
        return pd.DataFrame(columns=["pixel_id", "date", value_name, "t_index"])

    if {"pixel_id", "date", value_name}.issubset(df.columns):
        out = df[["pixel_id", "date", value_name]].copy()
        out["date"] = pd.to_datetime(out["date"], errors="coerce")
        out = out.dropna(subset=["pixel_id", "date"]) 
        out["t_index"] = (out["date"].astype("int64") // 10**9).astype("int64")
        return out

    band_cols = sorted([c for c in df.columns if c.startswith(f"{value_name}_b")])
    if "pixel_id" in df.columns and band_cols:
        melted = df[["pixel_id"] + band_cols].melt(
            id_vars=["pixel_id"], var_name="band", value_name=value_name
        )
        melted["t_index"] = (
            melted["band"].str.replace(f"{value_name}_b", "", regex=False).astype("int64")
        )
        melted["date"] = pd.NaT
        return melted.drop(columns=["band"]).sort_values(["pixel_id", "t_index"])

    raise KeyError(
        f"Unsupported format in {p}. Expected long (pixel_id,date,{value_name}) or wide {value_name}_b*"
    )


def _read_s1_shards_long(ts_shards_dir: Path) -> pd.DataFrame:
    files = sorted(ts_shards_dir.glob("ts_slice_*.parquet"))
    if not files:
        return pd.DataFrame(columns=["pixel_id", "date", "vv", "vh", "vv_minus_vh"])

    parts = []
    for p in files:
        df_one: Optional[pd.DataFrame] = None
        try:
            df_one = pd.read_parquet(p, columns=["pixel_id", "date", "VV_sg", "VH_sg"])
            df_one = df_one.rename(columns={"VV_sg": "vv", "VH_sg": "vh"})
        except Exception:
            try:
                df_one = pd.read_parquet(p, columns=["pixel_id", "date", "VV_12d", "VH_12d"])
                df_one = df_one.rename(columns={"VV_12d": "vv", "VH_12d": "vh"})
            except Exception as e:
                raise KeyError(
                    f"S1 shard missing VV/VH columns (need VV_sg/VH_sg or VV_12d/VH_12d): {p}"
                ) from e
        parts.append(df_one)

    df = pd.concat(parts, ignore_index=True)
    if df.empty or "date" not in df.columns:
        return pd.DataFrame(columns=["pixel_id", "date", "vv", "vh", "vv_minus_vh"])

    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["pixel_id", "date"]).copy()
    out = df[["pixel_id", "date", "vv", "vh"]].copy()
    out["vv_minus_vh"] = out["vv"] - out["vh"]
    return out.sort_values(["pixel_id", "date"])


def _make_composites(df_long: pd.DataFrame, value_cols, composite_days: int, agg: str):
    if df_long.empty:
        return df_long

    out = df_long
    use_dates = "date" in out.columns and out["date"].notna().any()

    if use_dates:
        out = out.dropna(subset=["date"]).copy()
        day_num = (out["date"].astype("int64") // (24 * 3600 * 10**9)).astype("int64")
        bucket = (day_num // composite_days) * composite_days
        out["period_start"] = pd.to_datetime(bucket, unit="D", origin="unix")
    else:
        if "t_index" not in out.columns:
            raise KeyError("Expected t_index for synthetic composite bucketing")
        bucket = (out["t_index"] // composite_days) * composite_days
        out["period_start"] = bucket.astype("int64")

    gb = out.groupby(["pixel_id", "period_start"], as_index=False)[list(value_cols)]
    if agg == "mean":
        return gb.mean(numeric_only=True)
    if agg == "min":
        return gb.min(numeric_only=True)
    if agg == "max":
        return gb.max(numeric_only=True)
    return gb.median(numeric_only=True)


def _summarize(df_comp: pd.DataFrame, value_col: str):
    if df_comp.empty:
        return pd.DataFrame(columns=["pixel_id"])

    s = df_comp[["pixel_id", "period_start", value_col]].copy()
    s[value_col] = pd.to_numeric(s[value_col], errors="coerce")

    gb = s.groupby("pixel_id")[value_col]
    out = pd.DataFrame(
        {
            "pixel_id": gb.mean().index.astype("int64"),
            f"{value_col}_mean": gb.mean().to_numpy(),
            f"{value_col}_max": gb.max().to_numpy(),
            f"{value_col}_median": gb.median().to_numpy(),
            f"{value_col}_amp": (gb.max() - gb.min()).to_numpy(),
        }
    )

    last = s.sort_values(["pixel_id", "period_start"]).groupby("pixel_id", as_index=False).tail(1)
    out = out.merge(last[["pixel_id", value_col]].rename(columns={value_col: f"{value_col}_last"}), on="pixel_id", how="left")
    return out


def _predict_combined_rules(df: pd.DataFrame, thresholds: PhenologyThresholds) -> pd.Series:
    stage = np.full(len(df), 0, dtype=np.uint8)

    ndvi_last = pd.to_numeric(df.get("ndvi_last", np.nan), errors="coerce").to_numpy(dtype=float)
    ndvi_max = pd.to_numeric(df.get("ndvi_max", np.nan), errors="coerce").to_numpy(dtype=float)
    ndvi_amp = pd.to_numeric(df.get("ndvi_amp", np.nan), errors="coerce").to_numpy(dtype=float)

    lswi_last = pd.to_numeric(df.get("lswi_last", np.nan), errors="coerce").to_numpy(dtype=float)
    lswi_mean = pd.to_numeric(df.get("lswi_mean", np.nan), errors="coerce").to_numpy(dtype=float)

    vh_last = pd.to_numeric(df.get("vh_last", np.nan), errors="coerce").to_numpy(dtype=float)
    vh_max = pd.to_numeric(df.get("vh_max", np.nan), errors="coerce").to_numpy(dtype=float)
    vh_amp = pd.to_numeric(df.get("vh_amp", np.nan), errors="coerce").to_numpy(dtype=float)
    vvvh_last = pd.to_numeric(df.get("vv_minus_vh_last", np.nan), errors="coerce").to_numpy(dtype=float)
    vvvh_amp = pd.to_numeric(df.get("vv_minus_vh_amp", np.nan), errors="coerce").to_numpy(dtype=float)
    vh_drop = vh_max - vh_last

    valid_core = np.isfinite(ndvi_last) | np.isfinite(lswi_last) | np.isfinite(vh_last)

    flooded = (
        valid_core
        & (ndvi_last <= float(thresholds.flooded_ndvi_last_max))
        & (lswi_last >= float(thresholds.flooded_lswi_last_min))
        & ((vh_last <= float(thresholds.flooded_vh_last_max)) | ~np.isfinite(vh_last))
    )

    vegetative = (
        valid_core
        & (ndvi_last > float(thresholds.vegetative_ndvi_last_min))
        & (ndvi_last < float(thresholds.vegetative_ndvi_last_max))
        & (ndvi_amp >= float(thresholds.vegetative_ndvi_amp_min))
        & ((vh_amp >= float(thresholds.vegetative_vh_amp_min)) | ~np.isfinite(vh_amp))
        & ~flooded
    )

    generative = (
        valid_core
        & (ndvi_max >= float(thresholds.generative_ndvi_max_min))
        & (ndvi_last >= float(thresholds.generative_ndvi_last_min))
        & (lswi_mean >= float(thresholds.generative_lswi_mean_min))
        & ((vh_last >= float(thresholds.generative_vh_last_min)) | ~np.isfinite(vh_last))
        & ~flooded
        & ~vegetative
    )

    harvest = (
        valid_core
        & (ndvi_max >= float(thresholds.harvest_ndvi_max_min))
        & (ndvi_last <= float(thresholds.harvest_ndvi_last_max))
        & (ndvi_amp >= float(thresholds.harvest_ndvi_amp_min))
        & (
            (vvvh_last >= float(thresholds.harvest_vvvh_last_min))
            | (vvvh_amp >= float(thresholds.harvest_vvvh_amp_min))
            | ~np.isfinite(vvvh_last)
        )
        & ((vh_drop >= float(thresholds.harvest_vh_drop_min)) | ~np.isfinite(vh_drop))
        & ~flooded
        & ~vegetative
        & ~generative
    )

    fallow = (
        valid_core
        & (ndvi_last <= float(thresholds.fallow_ndvi_last_max))
        & (lswi_last <= float(thresholds.fallow_lswi_last_max))
        & ((vh_last <= float(thresholds.fallow_vh_last_max)) | ~np.isfinite(vh_last))
        & ((vvvh_last <= float(thresholds.fallow_vvvh_last_max)) | ~np.isfinite(vvvh_last))
        & ~flooded
        & ~vegetative
        & ~generative
        & ~harvest
    )

    stage[flooded] = 1
    stage[vegetative] = 2
    stage[generative] = 3
    stage[harvest] = 4
    stage[fallow] = 5

    stage[(stage == 0) & valid_core] = 2
    return pd.Series(stage, index=df.index, name="phenology_stage")


def _resolve_latest_yyyymm(*dfs: pd.DataFrame) -> str:
    latest_ts = None
    for df in dfs:
        if df is None or df.empty or "date" not in df.columns:
            continue
        dt = pd.to_datetime(df["date"], errors="coerce")
        if dt.empty:
            continue
        one_max = dt.max()
        if pd.isna(one_max):
            continue
        if latest_ts is None or one_max > latest_ts:
            latest_ts = one_max
    if latest_ts is None:
        return datetime.utcnow().strftime("%Y%m")
    return latest_ts.strftime("%Y%m")


def _max_date_in_df(df: Optional[pd.DataFrame]) -> Optional[pd.Timestamp]:
    """Return max valid timestamp from a long-form time-series DataFrame."""
    if df is None or df.empty or "date" not in df.columns:
        return None
    dt = pd.to_datetime(df["date"], errors="coerce")
    if dt.empty:
        return None
    one_max = dt.max()
    if pd.isna(one_max):
        return None
    return one_max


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
) -> Dict[str, Any]:
    log = logger or _get_self_logger()
    step3_rice_extent_tif = Path(step3_rice_extent_tif)
    s1_ts_shards_dir = Path(s1_ts_shards_dir)
    s2_ndvi_parquet = Path(s2_ndvi_parquet)
    s2_lswi_parquet = Path(s2_lswi_parquet)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if not step3_rice_extent_tif.exists():
        raise FileNotFoundError(f"Step-3 rice extent GeoTIFF not found: {step3_rice_extent_tif}")

    thr = thresholds or PhenologyThresholds()
    comp_days = max(1, int(composite_days))
    comp_agg = str(composite_agg or "median").strip().lower() or "median"
    log.info(
        "Starting phenology classification aoi=%s composite_days=%s agg=%s",
        aoi_slug,
        comp_days,
        comp_agg,
    )

    log.info("Reading S2/S1 inputs")
    log.info("Building summary features with staged processing (memory-optimized)")
    latest_candidates: list[pd.Timestamp] = []

    # NDVI stage
    t_stage = time.perf_counter()
    ndvi_long = _read_s2_parquet_to_long(s2_ndvi_parquet, "ndvi")
    ndvi_max_date = _max_date_in_df(ndvi_long)
    if ndvi_max_date is not None:
        latest_candidates.append(ndvi_max_date)
    log.info(
        "Loaded NDVI input: rows=%s cols=%s elapsed=%.2fs path=%s",
        len(ndvi_long),
        len(ndvi_long.columns),
        time.perf_counter() - t_stage,
        s2_ndvi_parquet,
    )
    t_stage = time.perf_counter()
    ndvi_comp = _make_composites(ndvi_long, ["ndvi"], comp_days, comp_agg)
    log.info("Built NDVI composites: rows=%s elapsed=%.2fs", len(ndvi_comp), time.perf_counter() - t_stage)
    feat = _summarize(ndvi_comp, "ndvi")
    log.info("Summarized NDVI features: rows=%s", len(feat))
    del ndvi_long, ndvi_comp
    gc.collect()

    # LSWI stage
    t_stage = time.perf_counter()
    lswi_long = _read_s2_parquet_to_long(s2_lswi_parquet, "lswi")
    lswi_max_date = _max_date_in_df(lswi_long)
    if lswi_max_date is not None:
        latest_candidates.append(lswi_max_date)
    log.info(
        "Loaded LSWI input: rows=%s cols=%s elapsed=%.2fs path=%s",
        len(lswi_long),
        len(lswi_long.columns),
        time.perf_counter() - t_stage,
        s2_lswi_parquet,
    )
    t_stage = time.perf_counter()
    lswi_comp = _make_composites(lswi_long, ["lswi"], comp_days, comp_agg)
    log.info("Built LSWI composites: rows=%s elapsed=%.2fs", len(lswi_comp), time.perf_counter() - t_stage)
    lswi_feat = _summarize(lswi_comp, "lswi")
    if not lswi_feat.empty:
        feat = feat.merge(lswi_feat, on="pixel_id", how="outer")
    log.info("Merged LSWI features: rows=%s", len(feat))
    del lswi_long, lswi_comp, lswi_feat
    gc.collect()

    # S1 stage
    shard_count = len(list(s1_ts_shards_dir.glob("ts_slice_*.parquet")))
    log.info("Loading S1 shards: dir=%s shard_count=%s", s1_ts_shards_dir, shard_count)
    t_stage = time.perf_counter()
    s1_long = _read_s1_shards_long(s1_ts_shards_dir)
    s1_max_date = _max_date_in_df(s1_long)
    if s1_max_date is not None:
        latest_candidates.append(s1_max_date)
    log.info(
        "Loaded S1 input: rows=%s cols=%s elapsed=%.2fs",
        len(s1_long),
        len(s1_long.columns),
        time.perf_counter() - t_stage,
    )

    latest_yyyymm = (
        max(latest_candidates).strftime("%Y%m")
        if latest_candidates
        else datetime.utcnow().strftime("%Y%m")
    )
    out_phenology_tif = out_dir / f"{aoi_slug}_phenology_s1s2_{comp_days}d_{latest_yyyymm}.tif"
    out_phenology_features = out_dir / f"{aoi_slug}_phenology_s1s2_{comp_days}d_{latest_yyyymm}_features.parquet"
    log.info("Resolved output suffix latest_yyyymm=%s", latest_yyyymm)

    t_stage = time.perf_counter()
    s1_comp = _make_composites(s1_long, ["vv", "vh", "vv_minus_vh"], comp_days, comp_agg)
    log.info("Built S1 composites: rows=%s elapsed=%.2fs", len(s1_comp), time.perf_counter() - t_stage)
    for band in ["vv", "vh", "vv_minus_vh"]:
        one = _summarize(s1_comp, band)
        if not one.empty:
            feat = feat.merge(one, on="pixel_id", how="outer")
    log.info("Merged S1 features: rows=%s", len(feat))
    del s1_long, s1_comp
    gc.collect()

    feat["phenology_stage"] = _predict_combined_rules(feat, thr)
    feat.to_parquet(out_phenology_features, index=False)
    log.info("Saved features parquet: %s", out_phenology_features)

    with rasterio.open(step3_rice_extent_tif) as src:
        step3_arr = src.read(1)
        out_profile = src.profile.copy()
        h, w = src.height, src.width

    pheno_combined = np.zeros((h, w), dtype=np.uint8)
    valid_feat = feat[feat["phenology_stage"] > 0].copy()
    if not valid_feat.empty:
        pid = valid_feat["pixel_id"].to_numpy(dtype=np.int64)
        rows = pid // np.int64(w)
        cols = pid % np.int64(w)
        stage_vals = valid_feat["phenology_stage"].to_numpy(dtype=np.uint8)

        ok = (rows >= 0) & (rows < h) & (cols >= 0) & (cols < w)
        pheno_combined[rows[ok], cols[ok]] = stage_vals[ok]

    step3_rice = np.isfinite(step3_arr) & (step3_arr == 1)
    pheno_masked = np.where(step3_rice, pheno_combined, 0).astype(np.uint8)

    out_profile.update({"count": 1, "dtype": rasterio.uint8, "compress": "lzw", "nodata": 0})
    with rasterio.open(out_phenology_tif, "w", **out_profile) as dst:
        dst.write(pheno_masked, 1)

    log.info(
        "Phenology completed aoi=%s features=%s tif=%s",
        aoi_slug,
        out_phenology_features,
        out_phenology_tif,
    )

    class_counts = {
        int(k): int(v)
        for k, v in zip(*np.unique(pheno_masked, return_counts=True))
    }
    return {
        "aoi_slug": str(aoi_slug),
        "step3_rice_extent_tif": str(step3_rice_extent_tif),
        "s1_ts_shards_dir": str(s1_ts_shards_dir),
        "s2_ndvi_parquet": str(s2_ndvi_parquet),
        "s2_lswi_parquet": str(s2_lswi_parquet),
        "composite_days": int(comp_days),
        "composite_agg": str(comp_agg),
        "out_phenology_tif": str(out_phenology_tif),
        "out_phenology_features": str(out_phenology_features),
        # Backward-compatible keys kept for callers still reading old names.
        "out_combined_rule_tif": str(out_phenology_tif),
        "out_combined_rule_hybrid_tif": str(out_phenology_tif),
        "out_combined_rule_features": str(out_phenology_features),
        "class_counts_hybrid": class_counts,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Run rice phenology classification from Step-3 outputs"
    )
    parser.add_argument(
        "--aoi",
        type=str,
        default=None,
        help="AOI slug/name (optional). Defaults to AOI_SLUG/BALI_AOI_NAMES from config/env.",
    )
    args = parser.parse_args()

    logger = _get_self_logger()
    data_base = Path("/app/data")
    aoi_slug = _normalize_aoi_slug(args.aoi) or _resolve_default_aoi_slug()
    logger.info("Resolved AOI for phenology run: %s", aoi_slug)
    result = run_phenology_classification(
        step3_rice_extent_tif=data_base / "results" / "inference" / f"{aoi_slug}_class_xgb.tif",
        s1_ts_shards_dir=data_base / "results" / f"{aoi_slug}_ts_12d_sg_shards",
        s2_ndvi_parquet=data_base / "ndvi" / f"{aoi_slug}_ndvi.parquet",
        s2_lswi_parquet=data_base / "lswi" / f"{aoi_slug}_lswi.parquet",
        out_dir=data_base / "results" / "phenology",
        aoi_slug=aoi_slug,
        composite_days=30,
        composite_agg="median",
        thresholds=PhenologyThresholds(),
        logger=logger,
    )
    logger.info("Saved features: %s", result["out_phenology_features"])
    logger.info("Saved raster: %s", result["out_phenology_tif"])