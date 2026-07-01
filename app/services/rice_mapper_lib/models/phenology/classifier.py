from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import joblib
import numpy as np
import pandas as pd
from xgboost import XGBClassifier

from .constants import (
    PHENOLOGY_CLASS_NAMES,
    STAGE_TO_XGB_CLASS,
    TEMPORAL_FEATURE_COLUMNS,
    XGB_CLASS_TO_STAGE,
)
from .features import build_composite_features, ordinal_to_date_str


@dataclass(frozen=True)
class PhenologyThresholds:
    flooded_ndvi_last_max: float = 0.40
    flooded_lswi_last_min: float = 0.10
    flooded_vh_last_max: float = -15.0
    vegetative_ndvi_last_min: float = 0.40
    vegetative_ndvi_last_max: float = 0.72
    vegetative_ndvi_amp_min: float = 0.12
    vegetative_vh_amp_min: float = 0.90
    generative_ndvi_max_min: float = 0.72
    generative_ndvi_last_min: float = 0.62
    generative_lswi_mean_min: float = 0.00
    generative_vh_last_min: float = -13.5
    harvest_ndvi_max_min: float = 0.65
    harvest_ndvi_last_max: float = 0.55
    harvest_ndvi_amp_min: float = 0.18
    harvest_vvvh_last_min: float = 3.0
    harvest_vvvh_amp_min: float = 0.8
    harvest_vh_drop_min: float = 0.8
    fallow_ndvi_last_max: float = 0.35
    fallow_lswi_last_max: float = 0.05
    fallow_vh_last_max: float = -14.5
    fallow_vvvh_last_max: float = 2.2


def predict_combined_rules(df: pd.DataFrame, thresholds: PhenologyThresholds) -> pd.Series:
    """Rule-based phenology stage (legacy fallback / pseudo-label generator)."""
    stage = np.full(len(df), 0, dtype=np.uint8)

    def _col(name: str) -> np.ndarray:
        if name not in df.columns:
            return np.full(len(df), np.nan, dtype=float)
        return pd.to_numeric(df[name], errors="coerce").to_numpy(dtype=float)

    ndvi_last, ndvi_max, ndvi_amp = _col("ndvi_last"), _col("ndvi_max"), _col("ndvi_amp")
    lswi_last, lswi_mean = _col("lswi_last"), _col("lswi_mean")
    vh_last, vh_max, vh_amp = _col("vh_last"), _col("vh_max"), _col("vh_amp")
    vvvh_last, vvvh_amp = _col("vv_minus_vh_last"), _col("vv_minus_vh_amp")
    vh_drop = vh_max - vh_last
    valid_core = (
        np.isfinite(ndvi_last)
        | np.isfinite(lswi_last)
        | np.isfinite(vh_last)
        | np.isfinite(ndvi_max)
        | np.isfinite(lswi_mean)
        | np.isfinite(vh_max)
    )

    flooded = (
        valid_core
        & (ndvi_last <= thresholds.flooded_ndvi_last_max)
        & (lswi_last >= thresholds.flooded_lswi_last_min)
        & ((vh_last <= thresholds.flooded_vh_last_max) | ~np.isfinite(vh_last))
    )
    vegetative = (
        valid_core
        & (ndvi_last > thresholds.vegetative_ndvi_last_min)
        & (ndvi_last < thresholds.vegetative_ndvi_last_max)
        & (ndvi_amp >= thresholds.vegetative_ndvi_amp_min)
        & ((vh_amp >= thresholds.vegetative_vh_amp_min) | ~np.isfinite(vh_amp))
        & ~flooded
    )
    generative = (
        valid_core
        & (ndvi_max >= thresholds.generative_ndvi_max_min)
        & (ndvi_last >= thresholds.generative_ndvi_last_min)
        & (lswi_mean >= thresholds.generative_lswi_mean_min)
        & ((vh_last >= thresholds.generative_vh_last_min) | ~np.isfinite(vh_last))
        & ~flooded
        & ~vegetative
    )
    harvest = (
        valid_core
        & (ndvi_max >= thresholds.harvest_ndvi_max_min)
        & (ndvi_last <= thresholds.harvest_ndvi_last_max)
        & (ndvi_amp >= thresholds.harvest_ndvi_amp_min)
        & (
            (vvvh_last >= thresholds.harvest_vvvh_last_min)
            | (vvvh_amp >= thresholds.harvest_vvvh_amp_min)
            | ~np.isfinite(vvvh_last)
        )
        & ((vh_drop >= thresholds.harvest_vh_drop_min) | ~np.isfinite(vh_drop))
        & ~flooded
        & ~vegetative
        & ~generative
    )
    fallow = (
        valid_core
        & (ndvi_last <= thresholds.fallow_ndvi_last_max)
        & (lswi_last <= thresholds.fallow_lswi_last_max)
        & ((vh_last <= thresholds.fallow_vh_last_max) | ~np.isfinite(vh_last))
        & ((vvvh_last <= thresholds.fallow_vvvh_last_max) | ~np.isfinite(vvvh_last))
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


def train_phenology_xgb(
    temporal_features: pd.DataFrame,
    rule_labels: pd.Series,
    *,
    model_path: Path,
    logger: Optional[Any] = None,
) -> XGBClassifier:
    """Train XGBoost on temporal features using rule-based pseudo-labels."""
    feat_cols = [c for c in TEMPORAL_FEATURE_COLUMNS if c in temporal_features.columns]
    train_df = temporal_features.copy()
    train_df["label"] = rule_labels.reindex(train_df.index).fillna(0).astype(int)
    train_df = train_df[train_df["label"] > 0]
    if train_df.empty or len(feat_cols) < 3:
        raise ValueError("Insufficient labeled pixels for phenology XGBoost training")

    y_raw = train_df["label"].to_numpy(dtype=int)
    y = np.array([STAGE_TO_XGB_CLASS.get(int(v), 0) for v in y_raw], dtype=int)
    X = train_df[feat_cols].fillna(0.0).to_numpy(dtype=np.float32)
    n_classes = len(PHENOLOGY_CLASS_NAMES)

    model = XGBClassifier(
        n_estimators=120,
        max_depth=6,
        learning_rate=0.08,
        subsample=0.85,
        colsample_bytree=0.85,
        objective="multi:softprob",
        num_class=n_classes,
        eval_metric="mlogloss",
        random_state=42,
        n_jobs=4,
    )
    model.fit(X, y)
    model_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({"model": model, "feature_columns": feat_cols}, model_path)
    if logger:
        logger.info(
            "Trained phenology XGBoost: samples=%s features=%s model=%s",
            len(train_df),
            len(feat_cols),
            model_path,
        )
    return model


def load_phenology_xgb(model_path: Path) -> Tuple[Optional[XGBClassifier], List[str]]:
    p = Path(model_path)
    if not p.exists():
        return None, []
    payload = joblib.load(p)
    if isinstance(payload, dict):
        return payload.get("model"), list(payload.get("feature_columns") or [])
    return payload, TEMPORAL_FEATURE_COLUMNS


def predict_phenology_xgb(
    temporal_features: pd.DataFrame,
    *,
    model: XGBClassifier,
    feature_columns: List[str],
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (stage_ids, confidence, prob_matrix)."""
    cols = [c for c in feature_columns if c in temporal_features.columns]
    X = temporal_features[cols].fillna(0.0).to_numpy(dtype=np.float32)
    proba = model.predict_proba(X)
    pred_xgb = np.argmax(proba, axis=1)
    confidence = proba[np.arange(len(proba)), pred_xgb]
    stages = np.array([XGB_CLASS_TO_STAGE.get(int(i), 0) for i in pred_xgb], dtype=np.uint8)
    return stages, confidence, proba


def build_explainable_outputs(
    *,
    temporal_features: pd.DataFrame,
    profiles: pd.DataFrame,
    phenology_stage: np.ndarray,
    confidence: np.ndarray,
) -> pd.DataFrame:
    """Per-pixel explainable classification with temporal attribution."""
    out = temporal_features[["pixel_id"]].copy()
    out["phenology_stage"] = phenology_stage.astype(np.uint8)
    out["class_name"] = out["phenology_stage"].map(PHENOLOGY_CLASS_NAMES).fillna("unknown")
    out["confidence_score"] = confidence.astype(float)

    peak_dates = temporal_features.get("ndvi_peak_date_ord", pd.Series(dtype=float)).map(
        ordinal_to_date_str
    )
    flood_dates = temporal_features.get("flood_date_ord", pd.Series(dtype=float)).map(
        ordinal_to_date_str
    )
    harvest_dates = temporal_features.get("harvest_date_ord", pd.Series(dtype=float)).map(
        ordinal_to_date_str
    )

    out["peak_date"] = peak_dates
    out["flood_date"] = flood_dates
    out["harvest_date"] = harvest_dates
    out["start_date"] = out.apply(
        lambda r: _stage_start_date(r, flood_dates, peak_dates), axis=1
    )
    out["end_date"] = out.apply(
        lambda r: _stage_end_date(r, harvest_dates, peak_dates), axis=1
    )

    supporting: List[str] = []
    profile_by_pixel = {int(k): g for k, g in profiles.groupby("pixel_id")}
    for i, row in out.iterrows():
        pid = int(row["pixel_id"])
        grp = profile_by_pixel.get(pid)
        supporting.append(
            json.dumps(_supporting_observations(grp, row["class_name"]), default=str)
            if grp is not None and not grp.empty
            else "[]"
        )
    out["supporting_observations"] = supporting
    return out


def _stage_start_date(row: pd.Series, flood_dates: pd.Series, peak_dates: pd.Series) -> Optional[str]:
    cls = str(row.get("class_name", ""))
    if cls == "flooded":
        return row.get("flood_date") or row.get("peak_date")
    if cls in {"vegetative", "generative"}:
        return row.get("flood_date") or row.get("peak_date")
    return row.get("flood_date")


def _stage_end_date(row: pd.Series, harvest_dates: pd.Series, peak_dates: pd.Series) -> Optional[str]:
    cls = str(row.get("class_name", ""))
    if cls in {"harvest", "fallow"}:
        return row.get("harvest_date") or row.get("peak_date")
    if cls == "generative":
        return row.get("harvest_date") or row.get("peak_date")
    return row.get("harvest_date")


def _supporting_observations(grp: pd.DataFrame, class_name: str, max_obs: int = 8) -> List[Dict[str, Any]]:
    if grp is None or grp.empty:
        return []
    work = grp.sort_values("observation_date").copy()
    if class_name == "flooded" and "lswi" in work.columns:
        work = work.sort_values("lswi", ascending=False)
    elif class_name in {"vegetative", "generative"} and "ndvi" in work.columns:
        work = work.sort_values("ndvi", ascending=False)
    elif class_name in {"harvest", "fallow"} and "ndvi" in work.columns:
        work = work.sort_values("ndvi", ascending=True)

    obs = work.head(max_obs)
    records: List[Dict[str, Any]] = []
    for _, r in obs.iterrows():
        records.append(
            {
                "observation_date": str(r.get("observation_date", ""))[:10],
                "sensor": str(r.get("source_sensor", "")),
                "ndvi": _safe_float(r.get("ndvi")),
                "lswi": _safe_float(r.get("lswi")),
                "vv": _safe_float(r.get("vv")),
                "vh": _safe_float(r.get("vh")),
                "vv_vh_ratio": _safe_float(r.get("vv_vh_ratio")),
            }
        )
    return records


def _safe_float(v: Any) -> Optional[float]:
    try:
        f = float(v)
        return None if not np.isfinite(f) else f
    except Exception:
        return None


def _prefix_composite_row(grp: pd.DataFrame, end_idx: int) -> Dict[str, Any]:
    """Per-observation summary stats using observations up to and including end_idx."""
    sub = grp.iloc[: end_idx + 1]
    row: Dict[str, Any] = {}
    for col in ("ndvi", "lswi", "vv", "vh"):
        if col not in sub.columns:
            continue
        s = pd.to_numeric(sub[col], errors="coerce")
        if not s.notna().any():
            continue
        row[f"{col}_mean"] = float(s.mean())
        row[f"{col}_max"] = float(s.max())
        row[f"{col}_amp"] = float(s.max() - s.min())
        row[f"{col}_last"] = float(s.iloc[-1]) if pd.notna(s.iloc[-1]) else float("nan")
    if "vv_vh_ratio" in sub.columns:
        ratio = pd.to_numeric(sub["vv_vh_ratio"], errors="coerce")
        if ratio.notna().any():
            row["vv_minus_vh_mean"] = float(ratio.mean())
            row["vv_minus_vh_last"] = float(ratio.iloc[-1]) if pd.notna(ratio.iloc[-1]) else float("nan")
            row["vv_minus_vh_amp"] = float(ratio.max() - ratio.min())
    if "vv" in sub.columns and "vh" in sub.columns:
        diff = pd.to_numeric(sub["vv"], errors="coerce") - pd.to_numeric(sub["vh"], errors="coerce")
        if diff.notna().any():
            row.setdefault("vv_minus_vh_mean", float(diff.mean()))
            row.setdefault("vv_minus_vh_last", float(diff.iloc[-1]) if pd.notna(diff.iloc[-1]) else float("nan"))
            row.setdefault("vv_minus_vh_amp", float(diff.max() - diff.min()))
    return row


def build_pixel_stage_curves(
    grp: pd.DataFrame,
    *,
    thresholds: PhenologyThresholds,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Build ordered stage transition curves for one pixel.

    Each composite observation is classified using cumulative stats up to that date.
    Consecutive identical stages collapse to a single transition entry; when only one
    stage is detected across the period, the curve contains one entry.
    """
    if grp is None or grp.empty:
        return [], []

    work = grp.sort_values("observation_date", kind="mergesort").reset_index(drop=True)
    dated: List[Tuple[str, int]] = []
    for i in range(len(work)):
        obs_date = work.iloc[i].get("observation_date")
        if pd.isna(obs_date):
            continue
        feat = _prefix_composite_row(work, i)
        if not feat:
            continue
        stage = int(predict_combined_rules(pd.DataFrame([feat]), thresholds).iloc[0])
        if stage <= 0:
            continue
        dated.append((str(pd.Timestamp(obs_date).date()), stage))

    if not dated:
        return [], []

    unique_stages = {stage for _, stage in dated}
    if len(unique_stages) == 1:
        date, stage = dated[0]
        stage_entry = {"date": date, "phenology_stage": int(stage)}
        class_entry = {"date": date, "class_name": PHENOLOGY_CLASS_NAMES.get(int(stage), "unknown")}
        return [stage_entry], [class_entry]

    stage_curve: List[Dict[str, Any]] = []
    class_curve: List[Dict[str, Any]] = []
    prev_stage: Optional[int] = None
    for date, stage in dated:
        if prev_stage is None or stage != prev_stage:
            stage_curve.append({"date": date, "phenology_stage": int(stage)})
            class_curve.append(
                {"date": date, "class_name": PHENOLOGY_CLASS_NAMES.get(int(stage), "unknown")}
            )
            prev_stage = stage
    return stage_curve, class_curve


def classify_phenology(
    *,
    temporal_features: pd.DataFrame,
    profiles: pd.DataFrame,
    composite_summary: pd.DataFrame,
    thresholds: PhenologyThresholds,
    model_path: Path,
    use_xgboost: bool = True,
    retrain_xgb: bool = False,
    logger: Optional[Any] = None,
) -> pd.DataFrame:
    """
    Full classification pipeline: rule pseudo-labels → XGBoost → explainable outputs.
    """
    rule_labels = predict_combined_rules(composite_summary, thresholds)
    rule_by_pixel = composite_summary[["pixel_id"]].copy()
    rule_by_pixel["label"] = rule_labels.to_numpy()
    model, feat_cols = load_phenology_xgb(model_path)

    if use_xgboost and (model is None or retrain_xgb):
        try:
            train_labels = temporal_features.merge(rule_by_pixel, on="pixel_id", how="left")["label"]
            model = train_phenology_xgb(
                temporal_features,
                train_labels,
                model_path=model_path,
                logger=logger,
            )
            _, feat_cols = load_phenology_xgb(model_path)
        except Exception as exc:
            if logger:
                logger.warning("Phenology XGBoost training failed, using rules: %s", exc)
            model = None

    if model is not None and feat_cols:
        stages, confidence, _ = predict_phenology_xgb(
            temporal_features, model=model, feature_columns=feat_cols
        )
    else:
        rule_df = composite_summary[["pixel_id"]].copy()
        rule_df["phenology_stage"] = predict_combined_rules(composite_summary, thresholds).to_numpy()
        merged = temporal_features.merge(rule_df, on="pixel_id", how="left")
        stages = merged["phenology_stage"].fillna(0).to_numpy(dtype=np.uint8)
        confidence = np.where(stages > 0, 0.75, 0.0)

    if len(stages) > 0 and int(np.sum(stages > 0)) == 0:
        obs = pd.to_numeric(temporal_features.get("observation_count"), errors="coerce").fillna(0)
        has_signal = (
            temporal_features.get("ndvi_mean", pd.Series(np.nan)).notna()
            | temporal_features.get("ndvi_max", pd.Series(np.nan)).notna()
            | temporal_features.get("vh_max", pd.Series(np.nan)).notna()
            | temporal_features.get("lswi_max", pd.Series(np.nan)).notna()
        )
        fallback = (obs > 0) & has_signal.to_numpy()
        if int(np.sum(fallback)) > 0:
            if logger:
                logger.warning(
                    "All rule/model stages were 0; assigning vegetative fallback to %s pixels",
                    int(np.sum(fallback)),
                )
            stages = np.where(fallback, np.uint8(2), stages).astype(np.uint8)
            confidence = np.where(stages > 0, np.maximum(confidence, 0.5), confidence)

    return build_explainable_outputs(
        temporal_features=temporal_features,
        profiles=profiles,
        phenology_stage=stages,
        confidence=confidence,
    )
