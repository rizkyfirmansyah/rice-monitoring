from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.features import rasterize

from .paths import RiceMapperPaths
from app.services import config_store

std_logger = logging.getLogger(__name__)


def _to01(x: Any) -> int:
    s = str(x).lower().replace(" ", "").replace("-", "")
    return 1 if s in ("ricearea", "rice") else 0


def _encode_gridid(series: pd.Series) -> tuple[np.ndarray, pd.DataFrame]:
    cat = series.astype("category")
    codes = cat.cat.codes.to_numpy().astype("int32")
    codes = np.where(codes >= 0, codes + 1, -1).astype("int32")
    mapping = pd.DataFrame(
        {
            "code": np.arange(1, 1 + len(cat.cat.categories), dtype="int32"),
            "GRID_ID": cat.cat.categories.astype(str),
        }
    )
    return codes.astype("float32"), mapping


@dataclass(frozen=True)
class TrainingDataConfig:
    paths: RiceMapperPaths
    season1_shp: Optional[str] = None
    season2_shp: Optional[str] = None
    out_season1_tif: Optional[str] = None
    out_season2_tif: Optional[str] = None
    class_field: str = "class"
    grid_field: str = "GRID_ID"
    target_field: str = "TARGET_FID"
    area_field: str = "area_ha"


def _make_multiband_tif(
    *,
    template_tif: Path,
    shp_path: Path,
    out_tif: Path,
    class_field: str,
    grid_field: str,
    target_field: str,
    area_field: str,
    logger: Optional[Any] = None,
) -> Dict[str, Any]:
    log = logger or std_logger
    if not shp_path.exists():
        raise FileNotFoundError(f"Training shapefile not found: {shp_path}")
    if not template_tif.exists():
        raise FileNotFoundError(f"Template tif not found: {template_tif}")

    gdf = gpd.read_file(shp_path)
    with rasterio.open(template_tif) as src:
        template_crs = src.crs
        transform = src.transform
        width, height = src.width, src.height
        profile = src.profile.copy()
    gdf = gdf.to_crs(template_crs)

    class_vals = gdf[class_field].map(_to01).astype("float32")
    grid_codes = None
    grid_map = None
    if grid_field in gdf.columns:
        grid_codes, grid_map = _encode_gridid(gdf[grid_field])
    fid_vals = pd.to_numeric(gdf[target_field], errors="coerce").astype("float32") if target_field in gdf.columns else None
    area_vals = pd.to_numeric(gdf[area_field], errors="coerce").astype("float32") if area_field in gdf.columns else None

    bands: list[tuple[str, np.ndarray]] = [("CLASS01", class_vals.to_numpy())]
    if grid_codes is not None:
        bands.append(("GRID_ID_CODE", grid_codes))
    if fid_vals is not None:
        bands.append(("TARGET_FID", fid_vals.to_numpy()))
    if area_vals is not None:
        bands.append(("AREA_HA", area_vals.to_numpy()))

    profile.update(count=len(bands), dtype="float32", compress="DEFLATE", tiled=True)
    out_tif.parent.mkdir(parents=True, exist_ok=True)

    with rasterio.open(out_tif, "w", **profile) as dst:
        for i, (name, vals) in enumerate(bands, start=1):
            arr = rasterize(
                [(geom, float(v)) for geom, v in zip(gdf.geometry, vals)],
                out_shape=(height, width),
                transform=transform,
                fill=np.nan,
                all_touched=False,
                dtype="float32",
            )
            dst.write(arr, i)
            dst.set_band_description(i, name)
        dst.update_tags(
            CLASS01_MEANING='0="Non-rice", 1="Rice area"',
            GRID_ID_ENCODING="codes" if grid_codes is not None else "absent",
            TARGET_FID_ENCODING="numeric",
        )

    grid_map_csv = None
    if grid_map is not None:
        grid_map_csv = str(out_tif).replace(".tif", "_GRID_ID_codes.csv")
        grid_map.to_csv(grid_map_csv, index=False)

    log.info(f"[rice_mapper_lib] training_data: wrote {out_tif}")
    return {"raster": str(out_tif), "grid_map_csv": grid_map_csv, "bands": [b[0] for b in bands]}


def prepare_training_data_rasters(*, cfg: TrainingDataConfig, logger: Optional[Any] = None) -> Dict[str, Any]:
    """
    Reference-style `main_training_data.py`:
    Rasterize season training shapefiles onto 10m template.
    """
    log = logger or std_logger
    paths = cfg.paths
    paths.ensure_dirs()

    season1_shp = Path(cfg.season1_shp) if cfg.season1_shp else Path(
        config_store.get_str("BALI_SEASON1_SHP", str(paths.season1_training_shp))
    )
    season2_shp = Path(cfg.season2_shp) if cfg.season2_shp else Path(
        config_store.get_str("BALI_SEASON2_SHP", str(paths.season2_training_shp))
    )
    out1 = Path(cfg.out_season1_tif) if cfg.out_season1_tif else Path(
        config_store.get_str("BALI_LABEL_SEASON1_TIF", str(paths.season1_training_tif))
    )
    out2 = Path(cfg.out_season2_tif) if cfg.out_season2_tif else Path(
        config_store.get_str("BALI_LABEL_SEASON2_TIF", str(paths.season2_training_tif))
    )

    r1 = _make_multiband_tif(
        template_tif=paths.template_tif,
        shp_path=season1_shp,
        out_tif=out1,
        class_field=cfg.class_field,
        grid_field=cfg.grid_field,
        target_field=cfg.target_field,
        area_field=cfg.area_field,
        logger=log,
    )
    r2 = _make_multiband_tif(
        template_tif=paths.template_tif,
        shp_path=season2_shp,
        out_tif=out2,
        class_field=cfg.class_field,
        grid_field=cfg.grid_field,
        target_field=cfg.target_field,
        area_field=cfg.area_field,
        logger=log,
    )
    return {
        "season1": r1,
        "season2": r2,
        "season1_shp": str(season1_shp),
        "season2_shp": str(season2_shp),
    }

