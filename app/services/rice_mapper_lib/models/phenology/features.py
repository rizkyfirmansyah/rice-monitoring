from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from .constants import TEMPORAL_FEATURE_COLUMNS


def build_temporal_features(profiles: pd.DataFrame, *, logger: Optional[Any] = None) -> pd.DataFrame:
    """Per-pixel temporal feature stack from phenology_profiles."""
    if profiles.empty:
        return pd.DataFrame(columns=["pixel_id"] + TEMPORAL_FEATURE_COLUMNS)

    rows: List[Dict[str, Any]] = []
    for pixel_id, grp in profiles.groupby("pixel_id", sort=False):
        grp = grp.sort_values("observation_date")
        row: Dict[str, Any] = {"pixel_id": int(pixel_id)}
        row.update(_pixel_temporal_features(grp))
        rows.append(row)

    feat = pd.DataFrame(rows)
    if logger:
        logger.info("Built temporal features: pixels=%s", len(feat))
    return feat


def _pixel_temporal_features(grp: pd.DataFrame) -> Dict[str, Any]:
    out: Dict[str, Any] = {c: np.nan for c in TEMPORAL_FEATURE_COLUMNS}
    out["observation_count"] = int(len(grp))

    dates = pd.to_datetime(grp["observation_date"], errors="coerce")
    valid_dates = dates.dropna()
    if valid_dates.empty:
        return out

    t_ord = valid_dates.map(lambda d: d.toordinal()).to_numpy(dtype=float)

    for prefix, col in (
        ("ndvi", "ndvi"),
        ("lswi", "lswi"),
        ("vv", "vv"),
        ("vh", "vh"),
    ):
        if col not in grp.columns:
            continue
        vals = pd.to_numeric(grp[col], errors="coerce").to_numpy(dtype=float)
        mask = np.isfinite(vals)
        if not mask.any():
            continue
        v = vals[mask]
        out[f"{prefix}_min"] = float(np.nanmin(v))
        out[f"{prefix}_max"] = float(np.nanmax(v))
        if prefix == "ndvi":
            out["ndvi_mean"] = float(np.nanmean(v))
            out["ndvi_amplitude"] = float(np.nanmax(v) - np.nanmin(v))
            peak_i = int(np.nanargmax(v))
            out["ndvi_peak_date_ord"] = float(t_ord[mask][peak_i])
            out["ndvi_slope"] = _linear_slope(t_ord[mask], v)
        elif prefix == "lswi":
            out["lswi_slope"] = _linear_slope(t_ord[mask], v)
        elif prefix == "vv":
            out["vv_slope"] = _linear_slope(t_ord[mask], v)
        elif prefix == "vh":
            out["vh_slope"] = _linear_slope(t_ord[mask], v)

    if "vv_vh_ratio" in grp.columns:
        ratio = pd.to_numeric(grp["vv_vh_ratio"], errors="coerce")
        if ratio.notna().any():
            out["vv_vh_ratio_mean"] = float(ratio.mean())

    out["flood_date_ord"] = _detect_flood_date(grp, t_ord)
    out["harvest_date_ord"] = _detect_harvest_date(grp, t_ord)
    return out


def _linear_slope(x: np.ndarray, y: np.ndarray) -> float:
    if len(x) < 2 or not np.isfinite(x).all() or not np.isfinite(y).all():
        return float("nan")
    try:
        coef = np.polyfit(x.astype(float), y.astype(float), 1)
        return float(coef[0])
    except Exception:
        return float("nan")


def _detect_flood_date(grp: pd.DataFrame, t_ord: np.ndarray) -> float:
    """First date with flooded signal: low NDVI + elevated LSWI."""
    if "ndvi" not in grp.columns or "lswi" not in grp.columns:
        return float("nan")
    ndvi = pd.to_numeric(grp["ndvi"], errors="coerce")
    lswi = pd.to_numeric(grp["lswi"], errors="coerce")
    mask = ndvi.notna() & lswi.notna()
    if not mask.any():
        return float("nan")
    flooded = mask & (ndvi <= 0.40) & (lswi >= 0.10)
    if flooded.any():
        first_i = int(np.where(flooded.to_numpy())[0][0])
        return float(t_ord[first_i])
    return float("nan")


def _detect_harvest_date(grp: pd.DataFrame, t_ord: np.ndarray) -> float:
    """Date when NDVI drops after seasonal peak (post-heading senescence)."""
    if "ndvi" not in grp.columns:
        return float("nan")
    ndvi = pd.to_numeric(grp["ndvi"], errors="coerce").to_numpy(dtype=float)
    mask = np.isfinite(ndvi)
    if mask.sum() < 3:
        return float("nan")
    v = ndvi[mask]
    t = t_ord[mask]
    peak_i = int(np.argmax(v))
    if peak_i >= len(v) - 1:
        return float("nan")
    post = v[peak_i + 1 :]
    if len(post) == 0:
        return float("nan")
    drop = v[peak_i] - post
    if not np.any(drop >= 0.15):
        return float("nan")
    harvest_i = peak_i + 1 + int(np.argmax(drop))
    return float(t[harvest_i])


def ordinal_to_date_str(ordinal: float) -> Optional[str]:
    if not np.isfinite(ordinal):
        return None
    try:
        return pd.Timestamp.fromordinal(int(ordinal)).strftime("%Y-%m-%d")
    except Exception:
        return None


def build_composite_features(
    profiles: pd.DataFrame,
    *,
    composite_days: int,
    composite_agg: str = "median",
) -> pd.DataFrame:
    """
    Legacy-compatible per-pixel summary from composite windows (mean/max/amp/last).
    Used for rule-based fallback labels.
    """
    if profiles.empty:
        return pd.DataFrame(columns=["pixel_id"])

    rows: List[Dict[str, Any]] = []
    for pixel_id, grp in profiles.groupby("pixel_id", sort=False):
        grp = grp.sort_values("observation_date", kind="mergesort")
        row: Dict[str, Any] = {"pixel_id": int(pixel_id)}
        for col in ("ndvi", "lswi", "vv", "vh"):
            if col not in grp.columns:
                continue
            s = pd.to_numeric(grp[col], errors="coerce")
            if not s.notna().any():
                continue
            row[f"{col}_mean"] = float(s.mean())
            row[f"{col}_max"] = float(s.max())
            row[f"{col}_median"] = float(s.median())
            row[f"{col}_amp"] = float(s.max() - s.min())
            row[f"{col}_last"] = _last_valid(s)
        if "vv_vh_ratio" in grp.columns:
            ratio = pd.to_numeric(grp["vv_vh_ratio"], errors="coerce")
            if ratio.notna().any():
                row["vv_minus_vh_mean"] = float(ratio.mean())
                row["vv_minus_vh_last"] = _last_valid(ratio)
                row["vv_minus_vh_amp"] = float(ratio.max() - ratio.min())
        if "vv" in grp.columns and "vh" in grp.columns:
            vv = pd.to_numeric(grp["vv"], errors="coerce")
            vh = pd.to_numeric(grp["vh"], errors="coerce")
            diff = vv - vh
            if diff.notna().any():
                row["vv_minus_vh_mean"] = float(diff.mean())
                row["vv_minus_vh_last"] = _last_valid(diff)
                row["vv_minus_vh_amp"] = float(diff.max() - diff.min())
        rows.append(row)
    return pd.DataFrame(rows)


def _last_valid(series: pd.Series) -> float:
    s = pd.to_numeric(series, errors="coerce").dropna()
    if s.empty:
        return float("nan")
    return float(s.iloc[-1])
