"""
DEM + slope regrid for inference (equivalent to main_DEM.py --inference).

- Reproject DEM to Bali 10 m template, compute slope.
- Write boundaries/dem/bali_elev_slope_utm32750_on_template.tif.
- Mask by AOI and write boundaries/dem/{AOI_SLUG}_elev_slope.parquet (+ optional TIF).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.features import rasterize

from .paths import RiceMapperPaths
from .prep_common import (
    read_template_profile,
    reproject_to_template,
    compute_slope_from_dem,
    write_two_band_tif,
)
from app.services import config_store

std_logger = logging.getLogger(__name__)


DEM_TIF_KEY = "BALI_DEM_TIF"
SUBPROV_SHP_KEY = "BALI_SUBPROV_SHP"
SUBPROV_FIELD_KEY = "BALI_SUBPROV_FIELD"
AOI_NAMES_KEY = "BALI_AOI_NAMES"


def run_dem_prep_inference(
    *,
    paths: RiceMapperPaths,
    dem_tif: Optional[str] = None,
    template_tif: Optional[str] = None,
    subprov_shp: Optional[str] = None,
    subprov_field: Optional[str] = None,
    aoi_names: Optional[List[str]] = None,
    write_inference_tif: bool = True,
    logger: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Run DEM + slope regrid for inference (equivalent to main_DEM.py --inference).

    Returns:
        Dict with keys: dem_tif, elev_slope_parquet, elev_slope_tif (if written), aoi_slug.
    """
    log = logger or std_logger
    paths.ensure_dirs()

    dem_path = Path(dem_tif) if dem_tif else Path(
        config_store.get_str(DEM_TIF_KEY, str(paths.boundaries_dir / "surfaceData" / "dem_to_s1.tif"))
    )
    tpl_path = Path(template_tif) if template_tif else paths.template_tif
    shp_path = Path(subprov_shp) if subprov_shp else Path(
        config_store.get_str(SUBPROV_SHP_KEY, str(paths.boundaries_dir / "administrative" / "district.shp"))
    )
    field = subprov_field or config_store.get_str(SUBPROV_FIELD_KEY, "district")
    names = aoi_names or [x.strip() for x in config_store.get_str(AOI_NAMES_KEY, paths.aoi_slug).split(",") if x.strip()]
    if not names:
        names = [paths.aoi_slug]

    if not dem_path.exists():
        raise FileNotFoundError(f"DEM raster not found: {dem_path}")
    if not tpl_path.exists():
        raise FileNotFoundError(f"Template raster not found: {tpl_path}")
    if not shp_path.exists():
        raise FileNotFoundError(f"Sub-province shapefile not found: {shp_path}")

    log.info(f"[rice_mapper_lib] prep_dem: AOI={names}, template={tpl_path}")

    # 1. Reproject DEM to template
    dem_utm, tmpl_profile = reproject_to_template(dem_path, tpl_path, dtype="float32")
    _, _, tmpl_transform, _, _ = read_template_profile(tpl_path)
    slope_deg = compute_slope_from_dem(dem_utm, tmpl_transform)

    # 2. Save full Bali elev+slope 2-band raster
    elev_slope_full = paths.elev_slope_template_tif
    write_two_band_tif(elev_slope_full, dem_utm, slope_deg, tmpl_profile)
    log.info(f"[rice_mapper_lib] prep_dem: wrote {elev_slope_full}")

    # 3. Mask by AOI and write inference parquet (+ optional TIF)
    with rasterio.open(tpl_path) as tmpl:
        tpl_crs = tmpl.crs
        H, W = tmpl.height, tmpl.width
        transform = tmpl.transform

    subprov = gpd.read_file(shp_path)
    subprov_sel = subprov[subprov[field].isin(names)]
    if subprov_sel.empty:
        raise ValueError(f"No AOI names found in shapefile {field}: {names}")
    subprov_sel = subprov_sel.to_crs(tpl_crs)

    unique_names = list(dict.fromkeys(subprov_sel[field].tolist()))
    name_to_id = {n: i + 1 for i, n in enumerate(unique_names)}
    shapes = [(g, name_to_id[n]) for g, n in zip(subprov_sel.geometry, subprov_sel[field])]
    subprov_id = rasterize(shapes, out_shape=(H, W), transform=transform, dtype="uint16")
    valid = subprov_id > 0

    elev_inf = dem_utm.copy()
    slope_inf = slope_deg.copy()
    elev_inf[~valid] = np.nan
    slope_inf[~valid] = np.nan

    infer_parquet = paths.elev_slope_inference_parquet
    infer_tif = paths.dem_dir / f"{paths.aoi_slug}_elev_slope.tif"

    if write_inference_tif:
        write_two_band_tif(infer_tif, elev_inf, slope_inf, tmpl_profile)
        log.info(f"[rice_mapper_lib] prep_dem: wrote {infer_tif}")

    r, c = np.where(valid)
    ids = subprov_id[r, c]
    pixel_id = r.astype("int64") * W + c.astype("int64")
    id_to_name = {v: k for k, v in name_to_id.items()}
    names_arr = np.vectorize(id_to_name.get)(ids)

    inf_df = pd.DataFrame({
        "row": r,
        "col": c,
        "pixel_id": pixel_id,
        "subprov_id": ids,
        "subprov": names_arr,
        "elevation": elev_inf[r, c],
        "slope_deg": slope_inf[r, c],
    })
    inf_df.to_parquet(infer_parquet, index=False)
    log.info(f"[rice_mapper_lib] prep_dem: wrote {infer_parquet}")

    return {
        "dem_tif": str(elev_slope_full),
        "elev_slope_parquet": str(infer_parquet),
        "elev_slope_tif": str(infer_tif) if write_inference_tif else None,
        "aoi_slug": paths.aoi_slug,
    }
