"""
Shared raster helpers for prep_dem, prep_ndvi, and prep_lswi.

Used by main_DEM-, main_ndvi-, and main_lswi-equivalent modules.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

import numpy as np
import rasterio
from rasterio.warp import reproject, Resampling


def read_template_profile(template_path: Path) -> tuple:
    """Return (profile, crs, transform, width, height)."""
    with rasterio.open(template_path) as src:
        profile = src.profile.copy()
        return profile, src.crs, src.transform, src.width, src.height


def reproject_to_template(
    src_path: Path,
    template_path: Path,
    *,
    resampling=Resampling.bilinear,
    dtype: str = "float32",
) -> tuple:
    """Reproject single-band raster to match template grid. Returns (array, profile)."""
    profile, _, dst_transform, dst_w, dst_h = read_template_profile(template_path)
    dst = np.full((dst_h, dst_w), np.nan, dtype=dtype)

    with rasterio.open(src_path) as src:
        reproject(
            rasterio.band(src, 1),
            dst,
            src_transform=src.transform,
            src_crs=src.crs,
            dst_transform=dst_transform,
            dst_crs=profile["crs"],
            src_nodata=src.nodata,
            dst_nodata=np.nan,
            resampling=resampling,
        )

    out_profile = profile.copy()
    out_profile.update(count=1, dtype=dtype, nodata=np.nan, compress="DEFLATE", tiled=True)
    return dst, out_profile


def reproject_multiband_to_template(
    src_path: Path,
    template_path: Path,
    *,
    resampling=Resampling.bilinear,
    dtype: str = "float32",
) -> tuple:
    """Reproject multi-band raster to template grid. Returns (array (nbands,H,W), profile)."""
    profile, _, dst_transform, dst_w, dst_h = read_template_profile(template_path)
    with rasterio.open(src_path) as src:
        nbands = src.count
        dst = np.full((nbands, dst_h, dst_w), np.nan, dtype=dtype)
        for b in range(1, nbands + 1):
            reproject(
                source=rasterio.band(src, b),
                destination=dst[b - 1, :, :],
                src_transform=src.transform,
                src_crs=src.crs,
                dst_transform=dst_transform,
                dst_crs=profile["crs"],
                resampling=resampling,
                src_nodata=src.nodata,
                dst_nodata=np.nan,
            )
    out_profile = profile.copy()
    out_profile.update(count=nbands, dtype=dtype, nodata=np.nan, compress="DEFLATE", tiled=True)
    return dst, out_profile


def compute_slope_from_dem(dem_arr: np.ndarray, transform: Any, in_degrees: bool = True) -> np.ndarray:
    """Compute slope from DEM using finite differences."""
    px = float(transform.a)
    py = float(-transform.e)
    dem64 = np.asarray(dem_arr, dtype="float64")
    gy, gx = np.gradient(dem64, py, px)
    slope_rad = np.arctan(np.hypot(gx, gy))
    slope = np.degrees(slope_rad) if in_degrees else np.tan(slope_rad) * 100.0
    slope[~np.isfinite(dem64)] = np.nan
    return slope.astype("float32")


def write_two_band_tif(
    path: Path,
    band1: np.ndarray,
    band2: np.ndarray,
    profile: Dict[str, Any],
    name1: str = "ELEVATION_M",
    name2: str = "SLOPE_DEG",
) -> None:
    """Write two-band float32 GeoTIFF with band descriptions."""
    prof = profile.copy()
    prof.update(count=2, dtype="float32", nodata=np.nan)
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(str(path), "w", **prof) as dst:
        dst.write(band1, 1)
        dst.set_band_description(1, name1)
        dst.write(band2, 2)
        dst.set_band_description(2, name2)


def write_multiband_tif(
    path: Path,
    arr: np.ndarray,
    profile: Dict[str, Any],
    band_prefix: str = "NDVI_",
    start_idx: int = 1,
) -> None:
    """Write multi-band float32 GeoTIFF with band descriptions."""
    bands, H, W = arr.shape
    prof = profile.copy()
    prof.update(count=bands, dtype="float32", nodata=np.nan)
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(str(path), "w", **prof) as dst:
        for i in range(bands):
            dst.write(arr[i].astype("float32"), i + 1)
            dst.set_band_description(i + 1, f"{band_prefix}{start_idx + i:02d}")
