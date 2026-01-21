from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

import joblib
import numpy as np
import pandas as pd
import pyarrow.dataset as ds
from loguru import logger as _loguru_logger
from xgboost import XGBClassifier

from .paths import RiceMapperPaths
from app.services import config_store


def _clean_cat(s: str) -> str:
    s = str(s).strip()
    out = []
    for ch in s:
        if ch.isalnum():
            out.append(ch)
        else:
            out.append("_")
    return "".join(out).strip("_")


def _load_parquet(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"Parquet input not found: {path}")
    try:
        return pd.read_parquet(path)
    except Exception:
        dset = ds.dataset(str(path), format="parquet")
        return dset.to_table().to_pandas()


def _normalize_id(df: pd.DataFrame) -> str:
    for col in ("pixel_id", "grid_id", "gridid", "id"):
        if col in df.columns:
            if col != "pixel_id":
                df.rename(columns={col: "pixel_id"}, inplace=True)
            return "pixel_id"
    raise KeyError("No pixel_id/grid_id column found in training data.")


def _resolve_label(df: pd.DataFrame, label_col: str) -> str:
    if label_col in df.columns:
        return label_col
    for c in ("label", "rice", "is_rice", "class", "target", "y"):
        if c in df.columns:
            return c
    raise KeyError(f"Label column not found (tried {label_col!r} and common alternatives).")


def _coerce_label(series: pd.Series) -> pd.Series:
    if pd.api.types.is_numeric_dtype(series):
        return series.astype("int64")
    mapping = {
        "rice": 1,
        "nonrice": 0,
        "non-rice": 0,
        "0": 0,
        "1": 1,
        "true": 1,
        "false": 0,
        "yes": 1,
        "no": 0,
    }
    vals = series.astype(str).str.strip().str.lower()
    out = vals.map(mapping)
    if out.isna().any():
        # Try numeric cast for any remaining values
        out = pd.to_numeric(vals, errors="coerce")
    return out.fillna(0).astype("int64")


@dataclass(frozen=True)
class TrainXGBConfig:
    paths: RiceMapperPaths
    s1_pixels_parquet: Optional[str] = None
    ndvi_parquet: Optional[str] = None
    lswi_parquet: Optional[str] = None
    dem_parquet: Optional[str] = None
    label_col: str = "label"
    model_out: Optional[str] = None
    max_rows: Optional[int] = None
    xgb_params: Optional[Dict[str, Any]] = None
    
def train_xgb_rice_model(*, cfg: TrainXGBConfig, logger: Optional[Any] = None) -> Dict[str, Any]:
    log = logger or _loguru_logger
    paths = cfg.paths
    paths.ensure_dirs()

    def _resolve_path(raw: Optional[str], default: Path) -> Path:
        if raw and str(raw).strip() not in (".", "./"):
            return Path(raw)
        return default

    s1_path = _resolve_path(cfg.s1_pixels_parquet, paths.results_dir / "s1_pixels_by_gridid.parquet")
    ndvi_path = _resolve_path(cfg.ndvi_parquet, paths.results_dir / "training_ndvi.parquet")
    lswi_path = _resolve_path(cfg.lswi_parquet, paths.results_dir / "training_lswi.parquet")
    dem_path = _resolve_path(cfg.dem_parquet, paths.results_dir / "training_elev_slope.parquet")
    model_out = _resolve_path(cfg.model_out, paths.results_dir / "model" / "xgb_rice_model.joblib")
    model_out.parent.mkdir(parents=True, exist_ok=True)

    df = _load_parquet(s1_path)
    _normalize_id(df)

    for extra_path in (ndvi_path, lswi_path, dem_path):
        if extra_path.exists():
            extra = _load_parquet(extra_path)
            _normalize_id(extra)
            df = df.merge(extra, on="pixel_id", how="left")

    label_col = _resolve_label(df, cfg.label_col)
    df[label_col] = _coerce_label(df[label_col])

    if cfg.max_rows:
        df = df.sample(n=min(int(cfg.max_rows), len(df)), random_state=42)

    subprov_col = None
    for col in ("subprov_name", "regency_name", "district_name"):
        if col in df.columns:
            subprov_col = col
            break

    subprov_categories = []
    if subprov_col:
        cleaned = df[subprov_col].astype(str).map(_clean_cat)
        subprov_categories = sorted({c for c in cleaned if c})
        if subprov_categories:
            dummies = pd.get_dummies(cleaned, prefix="subprov").astype("uint8")
            df = pd.concat([df, dummies], axis=1)

    feature_cols = []
    for col in df.columns:
        if col in ("pixel_id", label_col):
            continue
        if pd.api.types.is_numeric_dtype(df[col]):
            feature_cols.append(col)

    if not feature_cols:
        raise RuntimeError("No numeric feature columns found for training.")

    X = df[feature_cols].replace([np.inf, -np.inf], np.nan)
    medians = X.median(numeric_only=True)
    X = X.fillna(medians.to_dict())
    y = df[label_col].astype("int64")

    # default params defined as https://github.com/WRI-Indonesia/wri-rice-mapper/blob/main/main_ML.py within xgb_model variable
    params = {
        "n_estimators": 500,
        "learning_rate": 0.05,
        "max_depth": 10,
        "subsample": 0.85,
        "colsample_bytree": 0.8,
        "eval_metric": "logloss",
        "random_state": 42,
        "n_jobs": -1,
    }
    if cfg.xgb_params:
        params.update(cfg.xgb_params)

    model = XGBClassifier(**params)
    model.fit(X, y)

    from datetime import datetime
    artifact = {
        "model": model,
        "feature_cols": feature_cols,
        "feature_medians": medians,
        "trained_at": datetime.utcnow().isoformat() + "Z",
        "model_type": "XGBoost",
        "subprov_categories": subprov_categories,
    }
    joblib.dump(artifact, model_out)

    log.info(f"[rice_mapper_lib] train_xgb: saved model to {model_out}")

    return {
        "model_path": str(model_out),
        "rows": int(len(df)),
        "features": len(feature_cols),
        "label_col": label_col,
        "subprov_categories": subprov_categories,
        "inputs": {
            "s1_pixels": str(s1_path),
            "ndvi": str(ndvi_path),
            "lswi": str(lswi_path),
            "dem": str(dem_path),
        },
    }
