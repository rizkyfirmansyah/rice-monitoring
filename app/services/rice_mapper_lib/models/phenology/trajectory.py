from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.transform import xy
from shapely.geometry import Point

from .constants import PHENOLOGY_CLASS_NAMES


def build_phenology_timeseries_gpkg(
    *,
    profiles: pd.DataFrame,
    classification: pd.DataFrame,
    template_tif: Path,
    out_gpkg: Path,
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

    cls = classification[classification["phenology_stage"] > 0][
        ["pixel_id", "phenology_stage", "class_name", "confidence_score"]
    ].copy()
    if cls.empty:
        _write_empty_gpkg(out_gpkg, template_tif)
        return out_gpkg

    curves = _build_pixel_curves(profiles, cls["pixel_id"].astype(int).tolist())
    gdf = _profiles_to_points(curves, template_tif=template_tif)
    if gdf.empty:
        _write_empty_gpkg(out_gpkg, template_tif)
        return out_gpkg

    gdf = gdf.merge(cls, on="pixel_id", how="left")
    gdf["class_name"] = gdf["class_name"].fillna(
        gdf["phenology_stage"].map(PHENOLOGY_CLASS_NAMES)
    )
    gdf.to_file(out_gpkg, driver="GPKG", layer="phenology_timeseries")
    if logger:
        logger.info("Wrote phenology timeseries GPKG: %s features=%s", out_gpkg, len(gdf))
    return out_gpkg


def _build_pixel_curves(profiles: pd.DataFrame, pixel_ids: List[int]) -> pd.DataFrame:
    rows: List[Dict[str, Any]] = []
    wanted = set(int(p) for p in pixel_ids)
    for pixel_id, grp in profiles.groupby("pixel_id"):
        if int(pixel_id) not in wanted:
            continue
        grp = grp.sort_values("observation_date")
        rows.append(
            {
                "pixel_id": int(pixel_id),
                "ndvi_curve": json.dumps(_series_curve(grp, "ndvi"), default=str),
                "lswi_curve": json.dumps(_series_curve(grp, "lswi"), default=str),
                "vv_curve": json.dumps(_series_curve(grp, "vv"), default=str),
                "vh_curve": json.dumps(_series_curve(grp, "vh"), default=str),
            }
        )
    return pd.DataFrame(rows)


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
            columns=["pixel_id", "ndvi_curve", "lswi_curve", "vv_curve", "vh_curve", "geometry"],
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
            "phenology_stage": pd.Series(dtype="uint8"),
            "class_name": pd.Series(dtype="string"),
            "confidence_score": pd.Series(dtype="float64"),
        },
        geometry=[],
        crs=crs,
    )
    gdf.to_file(out_gpkg, driver="GPKG", layer="phenology_timeseries")
