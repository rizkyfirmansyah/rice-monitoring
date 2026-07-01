from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.transform import xy
from shapely.geometry import Point

from .classifier import PhenologyThresholds, build_pixel_stage_curves
from .constants import PHENOLOGY_CLASS_NAMES


def build_phenology_timeseries_gpkg(
    *,
    profiles: pd.DataFrame,
    classification: pd.DataFrame,
    template_tif: Path,
    out_gpkg: Path,
    thresholds: Optional[PhenologyThresholds] = None,
    logger: Optional[Any] = None,
) -> Path:
    """
    Write phenology_timeseries.gpkg with per-pixel temporal curves for QGIS inspection.
    """
    out_gpkg = Path(out_gpkg)
    out_gpkg.parent.mkdir(parents=True, exist_ok=True)

    if profiles.empty or classification.empty:
        _write_empty_gpkg(out_gpkg, template_tif)
        return out_gpkg

    cls_full = classification[classification["phenology_stage"] > 0].copy()
    if cls_full.empty:
        _write_empty_gpkg(out_gpkg, template_tif)
        return out_gpkg

    thr = thresholds or PhenologyThresholds()
    curves = _build_pixel_curves(
        profiles,
        cls_full,
        thresholds=thr,
    )
    gdf = _profiles_to_points(curves, template_tif=template_tif)
    if gdf.empty:
        _write_empty_gpkg(out_gpkg, template_tif)
        return out_gpkg

    summary_cols = [
        c
        for c in ("pixel_id", "phenology_stage", "class_name", "confidence_score")
        if c in cls_full.columns
    ]
    gdf = gdf.merge(cls_full[summary_cols].drop_duplicates("pixel_id"), on="pixel_id", how="left")
    gdf["class_name"] = gdf["class_name"].fillna(
        gdf["phenology_stage"].map(PHENOLOGY_CLASS_NAMES)
    )
    gdf.to_file(out_gpkg, driver="GPKG", layer="phenology_timeseries")
    if logger:
        logger.info("Wrote phenology timeseries GPKG: %s features=%s", out_gpkg, len(gdf))
    return out_gpkg


def _build_pixel_curves(
    profiles: pd.DataFrame,
    classification: pd.DataFrame,
    *,
    thresholds: PhenologyThresholds,
) -> pd.DataFrame:
    rows: List[Dict[str, Any]] = []
    cls_by_pixel = classification.set_index("pixel_id", drop=False)
    wanted = set(int(p) for p in classification["pixel_id"].astype(int).tolist())
    for pixel_id, grp in profiles.groupby("pixel_id"):
        if int(pixel_id) not in wanted:
            continue
        grp = grp.sort_values("observation_date")
        stage_curve, class_curve = build_pixel_stage_curves(grp, thresholds=thresholds)
        if not stage_curve and int(pixel_id) in cls_by_pixel.index:
            stage_curve, class_curve = _fallback_stage_curves(cls_by_pixel.loc[int(pixel_id)])
        rows.append(
            {
                "pixel_id": int(pixel_id),
                "ndvi_curve": json.dumps(_series_curve(grp, "ndvi"), default=str),
                "lswi_curve": json.dumps(_series_curve(grp, "lswi"), default=str),
                "vv_curve": json.dumps(_series_curve(grp, "vv"), default=str),
                "vh_curve": json.dumps(_series_curve(grp, "vh"), default=str),
                "phenology_stage_curve": json.dumps(stage_curve, default=str),
                "class_name_curve": json.dumps(class_curve, default=str),
            }
        )
    return pd.DataFrame(rows)


def _fallback_stage_curves(cls_row: pd.Series) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Single-entry curve from summary classification when per-observation staging is unavailable."""
    stage = int(cls_row.get("phenology_stage") or 0)
    if stage <= 0:
        return [], []
    class_name = str(cls_row.get("class_name") or PHENOLOGY_CLASS_NAMES.get(stage, "unknown"))
    date = (
        cls_row.get("start_date")
        or cls_row.get("peak_date")
        or cls_row.get("flood_date")
        or cls_row.get("harvest_date")
    )
    if not date or (isinstance(date, float) and np.isnan(date)):
        return [], []
    date_str = str(date)[:10]
    return (
        [{"date": date_str, "phenology_stage": stage}],
        [{"date": date_str, "class_name": class_name}],
    )


def _series_curve(grp: pd.DataFrame, col: str) -> List[Dict[str, Any]]:
    if col not in grp.columns:
        return []
    out: List[Dict[str, Any]] = []
    for _, r in grp.iterrows():
        val = r.get(col)
        if pd.isna(val):
            continue
        out.append(
            {
                "date": str(r.get("observation_date", ""))[:10],
                "value": float(val),
                "sensor": str(r.get("source_sensor", "")),
            }
        )
    return out


def _profiles_to_points(curves: pd.DataFrame, *, template_tif: Path) -> gpd.GeoDataFrame:
    if curves.empty:
        return gpd.GeoDataFrame(
            columns=[
                "pixel_id",
                "ndvi_curve",
                "lswi_curve",
                "vv_curve",
                "vh_curve",
                "phenology_stage_curve",
                "class_name_curve",
                "geometry",
            ],
            crs="EPSG:4326",
        )

    with rasterio.open(template_tif) as src:
        transform = src.transform
        crs = src.crs
        width = src.width

    geoms = []
    for pid in curves["pixel_id"].astype(np.int64):
        row = int(pid // width)
        col = int(pid % width)
        x, y = xy(transform, row, col, offset="center")
        geoms.append(Point(x, y))

    gdf = gpd.GeoDataFrame(curves.copy(), geometry=geoms, crs=crs)
    return gdf


def _write_empty_gpkg(out_gpkg: Path, template_tif: Path) -> None:
    crs = None
    try:
        with rasterio.open(template_tif) as src:
            crs = src.crs
    except Exception:
        crs = "EPSG:4326"
    gdf = gpd.GeoDataFrame(
        {
            "pixel_id": pd.Series(dtype="int64"),
            "ndvi_curve": pd.Series(dtype="string"),
            "lswi_curve": pd.Series(dtype="string"),
            "vv_curve": pd.Series(dtype="string"),
            "vh_curve": pd.Series(dtype="string"),
            "phenology_stage_curve": pd.Series(dtype="string"),
            "class_name_curve": pd.Series(dtype="string"),
            "phenology_stage": pd.Series(dtype="uint8"),
            "class_name": pd.Series(dtype="string"),
            "confidence_score": pd.Series(dtype="float64"),
        },
        geometry=[],
        crs=crs,
    )
    gdf.to_file(out_gpkg, driver="GPKG", layer="phenology_timeseries")
