"""
Phenology validation service — sample generation and accuracy assessment.

Mirrors scripts/rice_phenology_validation_metrics.ipynb:
  - Point geometry from phenology_timeseries.gpkg
  - Predictions from observation provenance parquet
  - Reference labels from polygon GPKG (spatial + temporal join)
"""
from __future__ import annotations

import json
import math
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import geopandas as gpd
import numpy as np
import pandas as pd
from sklearn.metrics import (
    accuracy_score,
    cohen_kappa_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)

from app.services.rice_mapper_lib.models.paths import slugify_aoi

CLASS_MAP = {
    "flooded": 1,
    "vegetative": 2,
    "generative": 3,
    "harvest": 4,
    "fallow": 5,
}
INT_TO_CLASS = {v: k for k, v in CLASS_MAP.items()}
CLASS_ORDER = ["flooded", "vegetative", "generative", "harvest", "fallow"]

_SAMPLES: Dict[str, Dict[str, Any]] = {}


def _base_data_dir() -> Path:
    import os
    from app.config import settings

    raw = (
        os.environ.get("BALI_BASE_DIR")
        or os.environ.get("DATA_BASE_DIR")
        or getattr(settings, "BALI_BASE_DIR", None)
        or "/app/data"
    )
    return Path(str(raw)).resolve()


def resolve_phenology_paths(aoi: str, year: Optional[int] = None) -> Dict[str, Any]:
    import os

    base = _base_data_dir()
    slug = slugify_aoi([aoi])
    phenology_dir = base / "results" / "phenology"

    point_gpkg = phenology_dir / f"{slug}_phenology_timeseries.gpkg"
    obs_files = sorted(phenology_dir.glob(f"{slug}_*_observation_provenance.parquet"))
    cls_files = sorted(phenology_dir.glob(f"{slug}_*_classification.parquet"))

    polygon_gpkg = Path(
        os.environ.get(
            "PHENOLOGY_VALIDATION_POLYGON_GPKG",
            str(base / "reference" / "fenologi_bali_2026.gpkg"),
        )
    )
    polygon_layer = os.environ.get(
        "PHENOLOGY_VALIDATION_POLYGON_LAYER",
        f"{slug.lower()}_1_jan_5_jun",
    )

    return {
        "aoi": aoi,
        "aoi_slug": slug,
        "year": year,
        "phenology_dir": phenology_dir,
        "point_gpkg": point_gpkg,
        "observation_parquet": obs_files[-1] if obs_files else None,
        "classification_parquet": cls_files[-1] if cls_files else None,
        "polygon_gpkg": polygon_gpkg,
        "polygon_layer": polygon_layer,
    }


def _parse_curve(raw: Any) -> Tuple[List[str], List[float]]:
    if raw is None or (isinstance(raw, float) and math.isnan(raw)):
        return [], []
    try:
        items = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return [], []
    if not isinstance(items, list):
        return [], []
    dates: List[str] = []
    values: List[float] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        date = str(item.get("date", ""))[:10]
        val = item.get("value")
        if not date or val is None:
            continue
        try:
            values.append(float(val))
            dates.append(date)
        except (TypeError, ValueError):
            continue
    return dates, values


def _profile_from_row(row: pd.Series, pixel_id: str) -> Dict[str, Any]:
    ndvi_dates, ndvi = _parse_curve(row.get("ndvi_curve"))
    lswi_dates, lswi = _parse_curve(row.get("lswi_curve"))
    vv_dates, vv = _parse_curve(row.get("vv_curve"))
    vh_dates, vh = _parse_curve(row.get("vh_curve"))
    dates = ndvi_dates or vh_dates or lswi_dates or vv_dates
    return {
        "dates": dates,
        "vh": vh if vh else [0.0] * len(dates),
        "vv": vv if vv else [0.0] * len(dates),
        "ndvi": ndvi if ndvi else [0.0] * len(dates),
        "lswi": lswi if lswi else [0.0] * len(dates),
        "evi": [],
        "stageMarkers": {},
    }


def _normalize_class_name(value: Any) -> Optional[str]:
    if value is None:
        return None
    name = str(value).strip().lower()
    if name in CLASS_MAP:
        return name
    for key in CLASS_MAP:
        if key in name:
            return key
    return None


def _load_points_gdf(paths: Dict[str, Any]) -> gpd.GeoDataFrame:
    point_gpkg = paths["point_gpkg"]
    if not point_gpkg.exists():
        raise FileNotFoundError(f"Phenology timeseries not found: {point_gpkg}")
    gdf = gpd.read_file(point_gpkg, layer="phenology_timeseries")
    if gdf.empty:
        raise ValueError(f"No features in phenology timeseries layer: {point_gpkg}")
    if gdf.crs is not None:
        gdf = gdf.to_crs(epsg=4326)
    return gdf


def _load_reference_polygons(paths: Dict[str, Any]) -> gpd.GeoDataFrame:
    polygon_gpkg = paths["polygon_gpkg"]
    layer = paths["polygon_layer"]
    if not polygon_gpkg.exists():
        raise FileNotFoundError(f"Reference polygon GPKG not found: {polygon_gpkg}")
    try:
        poly = gpd.read_file(polygon_gpkg, layer=layer)
    except Exception as exc:
        raise FileNotFoundError(
            f"Reference polygon layer '{layer}' not found in {polygon_gpkg}: {exc}"
        ) from exc
    if poly.empty:
        raise ValueError(f"Reference polygon layer '{layer}' is empty")
    poly["date_start"] = pd.to_datetime(poly.get("date_start"), dayfirst=True, errors="coerce")
    poly["date_end"] = pd.to_datetime(poly.get("date_end"), dayfirst=True, errors="coerce")
    return poly


def _load_observations(
    paths: Dict[str, Any],
    pixel_ids: Optional[set] = None,
    points_gdf: Optional[gpd.GeoDataFrame] = None,
) -> gpd.GeoDataFrame:
    obs_path = paths.get("observation_parquet")
    if obs_path is None or not Path(obs_path).exists():
        raise FileNotFoundError("Observation provenance parquet not found for AOI")

    obs = pd.read_parquet(obs_path)
    if pixel_ids is not None:
        obs = obs[obs["pixel_id"].isin(pixel_ids)]
    if obs.empty:
        raise ValueError("No observations for sampled pixels")

    points = (points_gdf if points_gdf is not None else _load_points_gdf(paths))[["pixel_id", "geometry"]]
    if pixel_ids is not None:
        points = points[points["pixel_id"].astype(int).isin(pixel_ids)]
    obs = obs.merge(points, on="pixel_id", how="left")
    obs = gpd.GeoDataFrame(obs, geometry="geometry", crs=points.crs)
    obs["observation_date"] = pd.to_datetime(obs.get("observation_date"), dayfirst=True, errors="coerce")
    return obs


def _reference_class_for_pixel(
    obs: gpd.GeoDataFrame,
    poly: gpd.GeoDataFrame,
    pixel_id: int,
) -> Optional[str]:
    subset = obs[obs["pixel_id"] == pixel_id]
    if subset.empty:
        return None

    if obs.crs != poly.crs:
        poly = poly.to_crs(obs.crs)

    joined = gpd.sjoin(
        subset,
        poly[["stage", "ph_stage", "date_start", "date_end", "geometry"]],
        predicate="within",
        how="inner",
    )
    if joined.empty:
        return None

    joined = joined[
        (joined["observation_date"] >= joined["date_start"])
        & (joined["observation_date"] <= joined["date_end"])
    ]
    if joined.empty:
        return None

    stage_val = joined.iloc[0].get("stage")
    try:
        stage_int = int(stage_val)
        return INT_TO_CLASS.get(stage_int)
    except (TypeError, ValueError):
        return _normalize_class_name(stage_val)


def _sample_pixel_ids(
    gdf: gpd.GeoDataFrame,
    sample_size: int,
    sampling_mode: str,
    reference_classes: Optional[Dict[int, str]] = None,
) -> List[int]:
    ids = gdf["pixel_id"].astype(int).tolist()
    n = min(max(1, sample_size), len(ids))
    rng = np.random.default_rng(42)

    if sampling_mode == "random":
        chosen = rng.choice(ids, size=n, replace=False)
        return [int(x) for x in chosen]

    if sampling_mode in ("stratified", "equal_class_allocation") and reference_classes:
        by_class: Dict[str, List[int]] = {k: [] for k in CLASS_ORDER}
        for pid in ids:
            cls = reference_classes.get(int(pid))
            if cls in by_class:
                by_class[cls].append(int(pid))

        active = [c for c in CLASS_ORDER if by_class[c]]
        if not active:
            chosen = rng.choice(ids, size=n, replace=False)
            return [int(x) for x in chosen]

        if sampling_mode == "equal_class_allocation":
            per_class = max(1, n // len(active))
            selected: List[int] = []
            for cls in active:
                pool = by_class[cls]
                take = min(per_class, len(pool))
                if take:
                    selected.extend(rng.choice(pool, size=take, replace=False).tolist())
            if len(selected) < n:
                remaining = [i for i in ids if i not in selected]
                extra = min(n - len(selected), len(remaining))
                if extra:
                    selected.extend(rng.choice(remaining, size=extra, replace=False).tolist())
            return selected[:n]

        # stratified proportional
        selected = []
        for cls in active:
            pool = by_class[cls]
            take = max(1, round(n * len(pool) / len(ids)))
            take = min(take, len(pool))
            selected.extend(rng.choice(pool, size=take, replace=False).tolist())
        selected = list(dict.fromkeys(selected))[:n]
        if len(selected) < n:
            remaining = [i for i in ids if i not in selected]
            extra = min(n - len(selected), len(remaining))
            if extra:
                selected.extend(rng.choice(remaining, size=extra, replace=False).tolist())
        return selected[:n]

    chosen = rng.choice(ids, size=n, replace=False)
    return [int(x) for x in chosen]


def _point_payload(row: gpd.GeoSeries, reference_class: str, predicted_class: Optional[str]) -> Dict[str, Any]:
    geom = row.geometry
    lon = float(geom.x) if geom is not None else 0.0
    lat = float(geom.y) if geom is not None else 0.0
    pixel_id = int(row["pixel_id"])
    ref = reference_class or _normalize_class_name(row.get("class_name")) or "vegetative"
    pred = predicted_class or _normalize_class_name(row.get("class_name")) or ref
    return {
        "id": f"pt_{pixel_id:05d}",
        "pixelId": pixel_id,
        "lon": round(lon, 4),
        "lat": round(lat, 4),
        "referenceClass": ref,
        "predictedClass": pred,
        "profile": _profile_from_row(row, f"pt_{pixel_id:05d}"),
    }


def _classes_from_point_gdf(gdf: gpd.GeoDataFrame) -> Dict[int, str]:
    """Fast class labels from timeseries GPKG class_name (no polygon join)."""
    if "pixel_id" not in gdf.columns or "class_name" not in gdf.columns:
        return {}
    tmp = gdf[["pixel_id", "class_name"]].dropna(subset=["class_name"]).copy()
    tmp["pixel_id"] = tmp["pixel_id"].astype(int)
    tmp["cls"] = tmp["class_name"].map(_normalize_class_name)
    tmp = tmp.dropna(subset=["cls"])
    return dict(zip(tmp["pixel_id"].tolist(), tmp["cls"].tolist()))


def _reference_classes_for_pixels(
    paths: Dict[str, Any],
    points_gdf: gpd.GeoDataFrame,
    pixel_ids: set,
) -> Dict[int, str]:
    """
    Attach reference labels for a small pixel set using one vectorized spatial join.
    Falls back to timeseries class_name when polygon/obs artifacts are unavailable.
    """
    subset = points_gdf[points_gdf["pixel_id"].astype(int).isin(pixel_ids)]
    fallback = _classes_from_point_gdf(subset)

    try:
        poly = _load_reference_polygons(paths)
        obs = _load_observations(paths, pixel_ids=pixel_ids, points_gdf=points_gdf)
    except Exception:
        return fallback

    if obs.crs != poly.crs:
        try:
            poly = poly.to_crs(obs.crs)
        except Exception:
            return fallback

    joined = gpd.sjoin(
        obs,
        poly[["stage", "ph_stage", "date_start", "date_end", "geometry"]],
        predicate="within",
        how="inner",
    )
    if joined.empty:
        return fallback

    joined = joined[
        (joined["observation_date"] >= joined["date_start"])
        & (joined["observation_date"] <= joined["date_end"])
    ]
    if joined.empty:
        return fallback

    # One label per pixel (first temporal match)
    joined = joined.sort_values("observation_date").drop_duplicates("pixel_id", keep="first")
    out = dict(fallback)
    for _, row in joined.iterrows():
        pid = int(row["pixel_id"])
        stage_val = row.get("stage")
        try:
            stage_int = int(stage_val)
            name = INT_TO_CLASS.get(stage_int)
        except (TypeError, ValueError):
            name = _normalize_class_name(stage_val)
        if name:
            out[pid] = name
    return out


def _predicted_classes_for_pixels(paths: Dict[str, Any], pixel_ids: set) -> Dict[int, str]:
    cls_path = paths.get("classification_parquet")
    if not cls_path or not Path(cls_path).exists():
        return {}
    try:
        cls_df = pd.read_parquet(cls_path, columns=["pixel_id", "class_name"])
    except Exception:
        cls_df = pd.read_parquet(cls_path)
    if "pixel_id" not in cls_df.columns or "class_name" not in cls_df.columns:
        return {}
    cls_df = cls_df[cls_df["pixel_id"].astype(int).isin(pixel_ids)].copy()
    cls_df["pixel_id"] = cls_df["pixel_id"].astype(int)
    cls_df["cls"] = cls_df["class_name"].map(_normalize_class_name)
    cls_df = cls_df.dropna(subset=["cls"])
    return dict(zip(cls_df["pixel_id"].tolist(), cls_df["cls"].tolist()))


def generate_validation_sample(
    *,
    aoi: str,
    year: int,
    sample_size: int,
    sampling_mode: str,
    layer: str = "phenology_timeseries",
    collection: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Generate a validation sample quickly:
      1) load timeseries points
      2) sample first (random / stratified on timeseries class_name)
      3) only then attach reference/predicted labels for the sampled subset
    """
    paths = resolve_phenology_paths(aoi, year)
    gdf = _load_points_gdf(paths)

    mode = sampling_mode.replace("-", "_").lower()
    if mode == "stratified_by_class":
        mode = "stratified"

    # Stratification uses fast class_name from timeseries — never per-pixel polygon joins.
    stratify_classes = _classes_from_point_gdf(gdf) if mode != "random" else None
    pixel_ids = _sample_pixel_ids(gdf, sample_size, mode, stratify_classes)
    pixel_id_set = set(pixel_ids)
    subset = gdf[gdf["pixel_id"].astype(int).isin(pixel_id_set)].copy()

    reference_classes = _reference_classes_for_pixels(paths, gdf, pixel_id_set)
    predicted = _predicted_classes_for_pixels(paths, pixel_id_set)

    points: List[Dict[str, Any]] = []
    for _, row in subset.iterrows():
        pid = int(row["pixel_id"])
        ref = reference_classes.get(pid) or _normalize_class_name(row.get("class_name")) or "vegetative"
        pred = predicted.get(pid) or _normalize_class_name(row.get("class_name")) or ref
        points.append(_point_payload(row, ref, pred))

    sample_id = f"sample_{slugify_aoi([aoi])}_{year}_{uuid.uuid4().hex[:8]}"
    record = {
        "sampleId": sample_id,
        "aoi": aoi,
        "year": year,
        "collection": collection,
        "layer": layer,
        "samplingMode": sampling_mode,
        "points": points,
        "paths": {k: str(v) for k, v in paths.items() if v is not None},
        "createdAt": datetime.utcnow().isoformat(),
    }
    _SAMPLES[sample_id] = record
    return {"sampleId": sample_id, "points": points, "progress": 100}


def get_validation_sample(sample_id: str) -> Dict[str, Any]:
    record = _SAMPLES.get(sample_id)
    if not record:
        raise KeyError(f"Sample not found: {sample_id}")
    return {
        "sampleId": sample_id,
        "points": record.get("points", []),
        "aoi": record.get("aoi"),
        "year": record.get("year"),
    }


def get_validation_profile(sample_id: str, point_id: str) -> Optional[Dict[str, Any]]:
    record = _SAMPLES.get(sample_id)
    if record:
        for point in record.get("points", []):
            if point.get("id") == point_id:
                return point
    # Fallback: parse point id
    try:
        pixel_id = int(str(point_id).replace("pt_", ""))
    except ValueError:
        return None
    if not record:
        return None
    paths = resolve_phenology_paths(record["aoi"], record.get("year"))
    gdf = _load_points_gdf(paths)
    row = gdf[gdf["pixel_id"].astype(int) == pixel_id]
    if row.empty:
        return None
    return _point_payload(row.iloc[0], "vegetative", None)


def _build_metrics_payload(joined: pd.DataFrame) -> Dict[str, Any]:
    y_true = joined["truth_stage"].astype(int)
    y_pred = joined["pred_stage"].astype(int)

    labels = sorted(set(y_true.tolist()) | set(y_pred.tolist()))
    cm = confusion_matrix(y_true, y_pred, labels=labels)

    accuracy = float(accuracy_score(y_true, y_pred))
    precision = float(precision_score(y_true, y_pred, average="weighted", zero_division=0))
    recall = float(recall_score(y_true, y_pred, average="weighted", zero_division=0))
    f1 = float(f1_score(y_true, y_pred, average="weighted", zero_division=0))
    kappa = float(cohen_kappa_score(y_true, y_pred))

    class_metrics = []
    for label in labels:
        cls_name = INT_TO_CLASS.get(int(label), str(label))
        mask_true = y_true == label
        tp = int(((y_true == label) & (y_pred == label)).sum())
        fp = int(((y_true != label) & (y_pred == label)).sum())
        fn = int(((y_true == label) & (y_pred != label)).sum())
        prec = tp / (tp + fp) if (tp + fp) else 0.0
        rec = tp / (tp + fn) if (tp + fn) else 0.0
        f1c = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
        class_metrics.append(
            {
                "className": cls_name,
                "precision": float(prec),
                "recall": float(rec),
                "f1": float(f1c),
                "support": int(mask_true.sum()),
            }
        )

    # Pad confusion matrix to 5x5 in class order
    ordered_labels = [CLASS_MAP[c] for c in CLASS_ORDER]
    full_cm = [[0 for _ in ordered_labels] for _ in ordered_labels]
    label_to_idx = {lab: i for i, lab in enumerate(ordered_labels)}
    for i, t in enumerate(y_true):
        p = y_pred.iloc[i]
        if int(t) in label_to_idx and int(p) in label_to_idx:
            full_cm[label_to_idx[int(t)]][label_to_idx[int(p)]] += 1

    return {
        "overallAccuracy": accuracy,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "kappa": kappa,
        "sampleSize": int(len(joined)),
        "confusionMatrix": full_cm,
        "classMetrics": class_metrics,
    }


def run_accuracy_assessment(
    *,
    sample_id: Optional[str],
    aoi: str,
    year: int,
    sample_size: int,
    stratify_by: str = "phenology_class",
) -> Dict[str, Any]:
    paths = resolve_phenology_paths(aoi, year)
    poly = _load_reference_polygons(paths)

    if sample_id and sample_id in _SAMPLES:
        pixel_ids = {
            int(str(p["id"]).replace("pt_", ""))
            for p in _SAMPLES[sample_id].get("points", [])
        }
    else:
        gdf = _load_points_gdf(paths)
        pixel_ids = set(_sample_pixel_ids(gdf, sample_size, "stratified"))

    obs = _load_observations(paths, pixel_ids=pixel_ids)
    if obs.crs != poly.crs:
        poly = poly.to_crs(obs.crs)

    joined = gpd.sjoin(
        obs,
        poly[["stage", "ph_stage", "date_start", "date_end", "geometry"]],
        predicate="within",
        how="inner",
    )
    joined = joined[
        (joined["observation_date"] >= joined["date_start"])
        & (joined["observation_date"] <= joined["date_end"])
    ]
    if joined.empty:
        raise ValueError("No spatial/temporal matches between observations and reference polygons")

    joined["pred_stage"] = joined["class_name"].astype(str).str.lower().map(CLASS_MAP)
    joined["truth_stage"] = joined["stage"]
    joined = joined.dropna(subset=["pred_stage", "truth_stage"])
    joined["pred_stage"] = joined["pred_stage"].astype(int)
    joined["truth_stage"] = joined["truth_stage"].astype(int)

    if len(joined) > sample_size:
        joined = joined.sample(n=sample_size, random_state=42)

    return _build_metrics_payload(joined)


def list_validation_projects(db: Any, districts: List[str], years: List[int]) -> List[Dict[str, Any]]:
    phenology_dir = _base_data_dir() / "results" / "phenology"
    projects = []
    for idx, name in enumerate(districts):
        slug = slugify_aoi([name])
        ts_gpkg = phenology_dir / f"{slug}_phenology_timeseries.gpkg"
        generated = None
        if ts_gpkg.exists():
            generated = datetime.utcfromtimestamp(ts_gpkg.stat().st_mtime).date().isoformat()
        projects.append(
            {
                "id": name,
                "name": name,
                "years": years,
                "collections": ["S1 12d SG", "HLS Sentinel-30", "HLS Landsat-30"],
                "version": f"v{idx + 1}",
                "generatedAt": generated or datetime.utcnow().date().isoformat(),
                "hasTimeseries": ts_gpkg.exists(),
            }
        )
    return projects


def find_latest_step3_pipeline(db: Any, aoi: str) -> Optional[Dict[str, Any]]:
    from app.database import JobStatus, PipelineExecution

    pipelines = (
        db.query(PipelineExecution)
        .filter(PipelineExecution.pipeline_name.in_(["step3_rice_inference", "master_pipeline"]))
        .order_by(PipelineExecution.created_at.desc())
        .limit(50)
        .all()
    )
    aoi_norm = aoi.strip().lower()
    for pipe in pipelines:
        if pipe.status != JobStatus.COMPLETED:
            continue
        steps = pipe.steps or []
        config_aoi = None
        for step in steps:
            cfg = step.get("config") or {}
            val = cfg.get("aoi") or cfg.get("AOI")
            if isinstance(val, list) and val:
                config_aoi = str(val[0])
            elif val:
                config_aoi = str(val)
        if config_aoi and config_aoi.strip().lower() == aoi_norm:
            results = pipe.results or {}
            rice = results.get("rice_inference") or {}
            return {
                "pipelineId": pipe.id,
                "status": str(pipe.status.value if hasattr(pipe.status, "value") else pipe.status),
                "completedAt": pipe.completed_at.isoformat() if pipe.completed_at else None,
                "step3JobId": rice.get("job_id"),
            }
    return None
