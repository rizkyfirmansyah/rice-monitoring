"""
Build multi-temporal NDVI / LSWI stacks from Sentinel-2 L2A BOA scene rasters.

Outputs align with Step-3 prep inputs (valid_values_* layout) and carry per-band
acquisition dates in GDAL band descriptions for phenology date resolution.
"""

from __future__ import annotations

import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import rasterio


_SCENE_DATE_RE = re.compile(r"_(\d{8})T\d{6}_")


def parse_scene_acquisition_date(path: Path) -> Optional[datetime]:
    """Parse acquisition timestamp from Sentinel-2 product filename."""
    match = _SCENE_DATE_RE.search(path.name)
    if not match:
        return None
    token = match.group(1)
    try:
        return datetime.strptime(token, "%Y%m%d")
    except ValueError:
        return None


def _collect_scene_index_files(
    scenes_dir: Path,
    *,
    aoi_slug: str,
    index_token: str,
) -> List[Tuple[datetime, Path]]:
    pattern = f"*_{aoi_slug}_{index_token}_30m_masked.tif"
    files = sorted(scenes_dir.glob(pattern))
    dated: List[Tuple[datetime, Path]] = []
    for fp in files:
        dt = parse_scene_acquisition_date(fp)
        if dt is None:
            continue
        dated.append((dt, fp))
    dated.sort(key=lambda x: x[0])
    return dated


def build_valid_values_stack(
    scenes_dir: Path,
    *,
    aoi_slug: str,
    index_token: str,
    output_path: Path,
) -> Dict[str, Any]:
    """
    Stack per-scene masked rasters (chronological) into one multi-band GeoTIFF.
    Band descriptions are ISO dates (YYYY-MM-DD).
    """
    scenes_dir = Path(scenes_dir)
    output_path = Path(output_path)
    dated_files = _collect_scene_index_files(scenes_dir, aoi_slug=aoi_slug, index_token=index_token)
    if not dated_files:
        return {
            "ok": False,
            "index": index_token,
            "reason": f"no_scene_rasters:{scenes_dir}",
            "output": None,
            "band_count": 0,
        }

    reference_profile = None
    bands: List[np.ndarray] = []
    band_dates: List[str] = []

    for dt, fp in dated_files:
        with rasterio.open(fp) as src:
            data = src.read(1).astype(np.float32)
            if reference_profile is None:
                reference_profile = src.profile.copy()
            elif (
                data.shape != bands[0].shape
                or src.transform != reference_profile.get("transform")
                or src.crs != reference_profile.get("crs")
            ):
                raise ValueError(f"Grid mismatch between S2 scene rasters: {fp.name}")
        bands.append(data)
        band_dates.append(dt.strftime("%Y-%m-%d"))

    assert reference_profile is not None
    out_profile = reference_profile.copy()
    out_profile.update(
        count=len(bands),
        dtype="float32",
        nodata=np.nan,
        compress="deflate",
        predictor=2,
        tiled=True,
        BIGTIFF="IF_SAFER",
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(output_path, "w", **out_profile) as dst:
        for i, (arr, bdate) in enumerate(zip(bands, band_dates), start=1):
            dst.write(arr, i)
            dst.set_band_description(i, bdate)

    return {
        "ok": True,
        "index": index_token,
        "output": str(output_path),
        "band_count": len(bands),
        "band_dates": band_dates,
        "scene_count": len(dated_files),
    }


def build_valid_values_stacks_from_scenes(
    *,
    scenes_dir: str | Path,
    aoi_slug: str,
    year: int,
    output_dir: str | Path,
) -> Dict[str, Any]:
    """Build NDVI and LSWI valid_values stacks for one AOI."""
    scenes_dir = Path(scenes_dir)
    output_dir = Path(output_dir)
    slug = aoi_slug.strip().lower().replace(" ", "_")
    slug = re.sub(r"[^a-z0-9]+", "_", slug).strip("_") or "aoi"

    ndvi_out = output_dir / f"valid_values_NDVI_{int(year)}.tif"
    lswi_out = output_dir / f"valid_values_LSWI_{int(year)}.tif"

    ndvi_res = build_valid_values_stack(
        scenes_dir, aoi_slug=slug, index_token="NDVI", output_path=ndvi_out
    )
    lswi_res = build_valid_values_stack(
        scenes_dir, aoi_slug=slug, index_token="LSWI", output_path=lswi_out
    )
    return {
        "ok": bool(ndvi_res.get("ok")) and bool(lswi_res.get("ok")),
        "year": int(year),
        "aoi_slug": slug,
        "ndvi": ndvi_res,
        "lswi": lswi_res,
        "scenes_dir": str(scenes_dir),
    }


def copy_stacks_to_prep_cog_paths(
    *,
    ndvi_stack: str | Path,
    lswi_stack: str | Path,
    ndvi_cog_dest: str | Path,
    lswi_cog_dest: str | Path,
) -> Dict[str, str]:
    """Copy S2 stacks into ndvi/ and lswi/ COG paths consumed by Step-3 prep."""
    ndvi_stack = Path(ndvi_stack)
    lswi_stack = Path(lswi_stack)
    ndvi_dest = Path(ndvi_cog_dest)
    lswi_dest = Path(lswi_cog_dest)
    ndvi_dest.parent.mkdir(parents=True, exist_ok=True)
    lswi_dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ndvi_stack, ndvi_dest)
    shutil.copy2(lswi_stack, lswi_dest)
    return {"ndvi_cog": str(ndvi_dest), "lswi_cog": str(lswi_dest)}
