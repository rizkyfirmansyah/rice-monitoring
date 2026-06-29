#!/usr/bin/env python3
"""
Sentinel-2 L2A BOA NDVI pipeline with Redis/RQ support.

Workflow:
1. Process each Sentinel-2 .SAFE / .zip scene
2. Resample B04, B08, B11, and SCL to 30m (template grid when provided)
3. Apply SCL cloud/shadow masking
4. Save masked NDVI and LSWI per scene
5. Build temporal valid_values stacks (band descriptions = acquisition dates)
6. Create temporal composites: min, median, max

Run as CLI:
python s2_ndvi_rq_pipeline.py process \
  --input /data/s2_raw \
  --output /data/ndvi \
  --aoi /data/aoi.geojson \
  --workers 4

python s2_ndvi_rq_pipeline.py composite \
  --ndvi-dir /data/ndvi/scenes \
  --output /data/ndvi/composites \
  --method median

Run with RQ:
python s2_ndvi_rq_pipeline.py enqueue \
  --input /data/s2_raw \
  --output /data/ndvi \
  --aoi /data/aoi.geojson
"""

import argparse
import json
import re
import shutil
import tempfile
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import List, Optional

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.io import MemoryFile
from rasterio.mask import mask
from rasterio.warp import calculate_default_transform, reproject


# ======================================================
# Config
# ======================================================

SCL_MASK_CLASSES = {
    0,   # No data
    1,   # Saturated / defective
    2,   # Dark area pixels
    3,   # Cloud shadows
    7,   # Unclassified / possible cloud
    8,   # Cloud medium probability
    9,   # Cloud high probability
    10,  # Thin cirrus
    11,  # Snow / ice
}

STRICT_SCL_MASK_CLASSES = {
    0,   # No data
    1,   # Saturated / defective
    2,   # Dark area pixels
    3,   # Cloud shadows
    6,   # Water
    7,   # Unclassified / possible cloud
    8,   # Cloud medium probability
    9,   # Cloud high probability
    10,  # Thin cirrus
    11,  # Snow / ice
}


# ======================================================
# Input discovery
# ======================================================

def collect_scenes(input_dir: Path) -> List[Path]:
    safe_dirs = list(input_dir.rglob("*.SAFE"))
    zip_files = list(input_dir.rglob("*.zip"))
    return safe_dirs + zip_files


def extract_zip(zip_path: Path, tmp_dir: Path) -> Path:
    with zipfile.ZipFile(zip_path, "r") as z:
        z.extractall(tmp_dir)

    safe_dirs = list(tmp_dir.rglob("*.SAFE"))

    if not safe_dirs:
        raise FileNotFoundError(f"No .SAFE folder found inside {zip_path}")

    return safe_dirs[0]


def find_band(safe_dir: Path, band: str) -> Path:
    matches = list(safe_dir.rglob(f"*_{band}_10m.jp2"))

    if not matches:
        raise FileNotFoundError(f"Band {band} not found in {safe_dir}")

    return matches[0]


def find_scl(safe_dir: Path) -> Path:
    matches = list(safe_dir.rglob("*_SCL_20m.jp2"))

    if not matches:
        raise FileNotFoundError(f"SCL band not found in {safe_dir}")

    return matches[0]


# ======================================================
# AOI
# ======================================================

def load_aoi(aoi_path: Optional[str]):
    if not aoi_path:
        return None

    import geopandas as gpd

    gdf = gpd.read_file(aoi_path)

    if gdf.empty:
        raise ValueError("AOI file is empty")

    return gdf


def clip_array_with_aoi(data: np.ndarray, profile: dict, aoi_gdf):
    if aoi_gdf is None:
        return data, profile

    aoi_gdf = aoi_gdf.to_crs(profile["crs"])

    temp_profile = profile.copy()
    temp_profile.update(
        driver="GTiff",
        count=1,
        dtype=str(data.dtype),
        nodata=np.nan if np.issubdtype(data.dtype, np.floating) else 0,
    )

    with MemoryFile() as memfile:
        with memfile.open(**temp_profile) as dataset:
            dataset.write(data, 1)

            clipped, clipped_transform = mask(
                dataset,
                aoi_gdf.geometry,
                crop=True,
                nodata=temp_profile["nodata"],
            )

    clipped_profile = profile.copy()
    clipped_profile.update(
        height=clipped.shape[1],
        width=clipped.shape[2],
        transform=clipped_transform,
    )

    return clipped[0], clipped_profile


def sanitize_slug(value: Optional[str], default: str = "aoi") -> str:
    text = (value or "").strip().lower()
    if not text:
        return default
    cleaned = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return cleaned or default


# ======================================================
# Raster processing
# ======================================================

def resample_band_to_30m(src_path: Path, dst_crs=None):
    with rasterio.open(src_path) as src:
        src_crs = src.crs
        dst_crs = dst_crs or src_crs

        transform, width, height = calculate_default_transform(
            src.crs,
            dst_crs,
            src.width,
            src.height,
            *src.bounds,
            resolution=30,
        )

        profile = src.profile.copy()
        profile.update(
            driver="GTiff",
            crs=dst_crs,
            transform=transform,
            width=width,
            height=height,
            count=1,
            dtype="float32",
            nodata=np.nan,
            compress="deflate",
            predictor=2,
            tiled=True,
            blockxsize=512,
            blockysize=512,
            BIGTIFF="IF_SAFER",
        )

        data = np.empty((height, width), dtype=np.float32)

        reproject(
            source=rasterio.band(src, 1),
            destination=data,
            src_transform=src.transform,
            src_crs=src.crs,
            dst_transform=transform,
            dst_crs=dst_crs,
            resampling=Resampling.bilinear,
            num_threads=2,
        )

    return data, profile


def load_template_profile(template_path: Optional[str]):
    if not template_path:
        return None

    with rasterio.open(template_path) as src:
        return {
            "crs": src.crs,
            "transform": src.transform,
            "width": src.width,
            "height": src.height,
        }


def resample_band_to_template(src_path: Path, template_profile: dict):
    with rasterio.open(src_path) as src:
        data = np.empty(
            (template_profile["height"], template_profile["width"]),
            dtype=np.float32,
        )

        reproject(
            source=rasterio.band(src, 1),
            destination=data,
            src_transform=src.transform,
            src_crs=src.crs,
            dst_transform=template_profile["transform"],
            dst_crs=template_profile["crs"],
            resampling=Resampling.bilinear,
            num_threads=2,
        )

        profile = src.profile.copy()

    profile.update(
        driver="GTiff",
        crs=template_profile["crs"],
        transform=template_profile["transform"],
        width=template_profile["width"],
        height=template_profile["height"],
        count=1,
        dtype="float32",
        nodata=np.nan,
        compress="deflate",
        predictor=2,
        tiled=True,
        blockxsize=512,
        blockysize=512,
        BIGTIFF="IF_SAFER",
    )
    return data, profile


def resample_scl_to_match(scl_path: Path, reference_profile: dict):
    with rasterio.open(scl_path) as src:
        data = np.empty(
            (reference_profile["height"], reference_profile["width"]),
            dtype=np.uint8,
        )

        reproject(
            source=rasterio.band(src, 1),
            destination=data,
            src_transform=src.transform,
            src_crs=src.crs,
            dst_transform=reference_profile["transform"],
            dst_crs=reference_profile["crs"],
            resampling=Resampling.nearest,
            num_threads=2,
        )

    return data


def calculate_lswi(nir: np.ndarray, swir: np.ndarray):
    """LSWI = (NIR - SWIR) / (NIR + SWIR); matches HLS convention (B08 / B11)."""
    nir = nir.astype(np.float32)
    swir = swir.astype(np.float32)
    denominator = nir + swir
    lswi = np.full(nir.shape, np.nan, dtype=np.float32)
    valid = denominator != 0
    lswi[valid] = (nir[valid] - swir[valid]) / denominator[valid]
    lswi[(lswi < -1) | (lswi > 1)] = np.nan
    return lswi


def calculate_ndvi(red: np.ndarray, nir: np.ndarray):
    red = red.astype(np.float32)
    nir = nir.astype(np.float32)

    denominator = nir + red
    ndvi = np.full(red.shape, np.nan, dtype=np.float32)

    valid = denominator != 0
    ndvi[valid] = (nir[valid] - red[valid]) / denominator[valid]

    ndvi[(ndvi < -1) | (ndvi > 1)] = np.nan

    return ndvi


def create_scl_mask(scl: np.ndarray):
    return np.isin(scl, list(SCL_MASK_CLASSES))


def create_strict_scl_mask(scl: np.ndarray):
    return np.isin(scl, list(STRICT_SCL_MASK_CLASSES))


def dilate_mask(mask: np.ndarray, radius: int = 1):
    radius = max(0, int(radius))
    if radius == 0:
        return mask

    out = mask.copy()
    for _ in range(radius):
        padded = np.pad(out, ((1, 1), (1, 1)), mode="edge")
        out = (
            padded[1:-1, 1:-1]
            | padded[:-2, :-2]
            | padded[:-2, 1:-1]
            | padded[:-2, 2:]
            | padded[1:-1, :-2]
            | padded[1:-1, 2:]
            | padded[2:, :-2]
            | padded[2:, 1:-1]
            | padded[2:, 2:]
        )
    return out


def write_geotiff(data: np.ndarray, profile: dict, output_path: Path, tags: Optional[dict] = None):
    output_path.parent.mkdir(parents=True, exist_ok=True)

    out_profile = profile.copy()
    out_profile.update(
        driver="GTiff",
        count=1,
        dtype="float32",
        nodata=np.nan,
        compress="deflate",
        predictor=2,
        tiled=True,
        blockxsize=512,
        blockysize=512,
        BIGTIFF="IF_SAFER",
    )

    with rasterio.open(output_path, "w", **out_profile) as dst:
        dst.write(data.astype(np.float32), 1)

        if tags:
            dst.update_tags(**tags)


# ======================================================
# Per-scene NDVI job
# ======================================================

def process_single_scene(
    scene_path: str,
    output_dir: str,
    aoi_path: Optional[str] = None,
    aoi_name: Optional[str] = None,
    template_tif: Optional[str] = None,
    use_strict_scl: bool = True,
    cloud_dilation_px: int = 1,
    overwrite: bool = False,
):
    scene_path = Path(scene_path)
    output_dir = Path(output_dir)
    scene_output_dir = output_dir / "scenes"
    aoi_gdf = load_aoi(aoi_path)

    tmp_dir = None

    try:
        if scene_path.suffix.lower() == ".zip":
            tmp_dir = tempfile.mkdtemp()
            safe_dir = extract_zip(scene_path, Path(tmp_dir))
            scene_name = scene_path.stem
        elif scene_path.name.endswith(".SAFE"):
            safe_dir = scene_path
            scene_name = scene_path.name.replace(".SAFE", "")
        else:
            raise ValueError(f"Unsupported input: {scene_path}")

        aoi_slug = sanitize_slug(aoi_name)
        output_path = scene_output_dir / f"{scene_name}_{aoi_slug}_NDVI_30m_masked.tif"
        lswi_output_path = scene_output_dir / f"{scene_name}_{aoi_slug}_LSWI_30m_masked.tif"
        metadata_path = scene_output_dir / f"{scene_name}_{aoi_slug}_metadata.json"

        if output_path.exists() and lswi_output_path.exists() and not overwrite:
            return {
                "status": "skipped",
                "scene": scene_name,
                "output": str(output_path),
                "lswi_output": str(lswi_output_path),
            }

        red_path = find_band(safe_dir, "B04")
        nir_path = find_band(safe_dir, "B08")
        swir_path = find_band(safe_dir, "B11")
        scl_path = find_scl(safe_dir)

        template_profile = load_template_profile(template_tif)
        if template_profile is not None:
            red, profile = resample_band_to_template(red_path, template_profile)
            nir, _ = resample_band_to_template(nir_path, template_profile)
            swir, _ = resample_band_to_template(swir_path, template_profile)
        else:
            red, profile = resample_band_to_30m(red_path)
            nir, _ = resample_band_to_30m(nir_path, dst_crs=profile["crs"])
            swir, _ = resample_band_to_30m(swir_path, dst_crs=profile["crs"])

        scl = resample_scl_to_match(scl_path, profile)

        ndvi = calculate_ndvi(red, nir)
        lswi = calculate_lswi(nir, swir)
        cloud_mask = create_strict_scl_mask(scl) if use_strict_scl else create_scl_mask(scl)
        cloud_mask = dilate_mask(cloud_mask, radius=cloud_dilation_px)
        ndvi[cloud_mask] = np.nan
        lswi[cloud_mask] = np.nan

        ndvi, profile = clip_array_with_aoi(ndvi, profile, aoi_gdf)
        lswi, _ = clip_array_with_aoi(lswi, profile, aoi_gdf)

        valid_pixels = int(np.count_nonzero(~np.isnan(ndvi)))
        total_pixels = int(ndvi.size)
        valid_ratio = valid_pixels / total_pixels if total_pixels else 0

        write_geotiff(
            ndvi,
            profile,
            output_path,
            tags={
                "index": "NDVI",
                "formula": "(B08 - B04) / (B08 + B04)",
                "resolution": "30m",
                "cloud_mask": "SCL",
                "masked_classes": ",".join(
                    map(str, sorted(STRICT_SCL_MASK_CLASSES if use_strict_scl else SCL_MASK_CLASSES))
                ),
                "strict_scl": str(bool(use_strict_scl)).lower(),
                "cloud_dilation_px": str(int(cloud_dilation_px)),
                "valid_pixel_ratio": str(valid_ratio),
            },
        )

        write_geotiff(
            lswi,
            profile,
            lswi_output_path,
            tags={
                "index": "LSWI",
                "formula": "(B08 - B11) / (B08 + B11)",
                "resolution": "30m",
                "cloud_mask": "SCL",
                "masked_classes": ",".join(
                    map(str, sorted(STRICT_SCL_MASK_CLASSES if use_strict_scl else SCL_MASK_CLASSES))
                ),
                "strict_scl": str(bool(use_strict_scl)).lower(),
                "cloud_dilation_px": str(int(cloud_dilation_px)),
                "valid_pixel_ratio": str(valid_ratio),
            },
        )

        acq_dt = None
        try:
            from app.services.sentinel_toolkit_lib.s2_optical_timeseries import parse_scene_acquisition_date

            acq_dt = parse_scene_acquisition_date(Path(scene_name + ".SAFE"))
            if acq_dt is None:
                acq_dt = parse_scene_acquisition_date(scene_path)
        except Exception:
            acq_dt = None

        metadata = {
            "scene": scene_name,
            "scene_id": scene_name,
            "source": str(scene_path),
            "output": str(output_path),
            "lswi_output": str(lswi_output_path),
            "acquisition_date": acq_dt.strftime("%Y-%m-%d") if acq_dt else None,
            "valid_pixels": valid_pixels,
            "total_pixels": total_pixels,
            "valid_ratio": valid_ratio,
            "scl_mask_classes": sorted(STRICT_SCL_MASK_CLASSES if use_strict_scl else SCL_MASK_CLASSES),
            "strict_scl": bool(use_strict_scl),
            "cloud_dilation_px": int(cloud_dilation_px),
            "aoi_name": aoi_slug,
            "template_tif": str(template_tif) if template_tif else None,
            "source_sensor": "Sentinel-2",
        }

        metadata_path.write_text(json.dumps(metadata, indent=2))

        return {
            "status": "success",
            "scene": scene_name,
            "output": str(output_path),
            "lswi_output": str(lswi_output_path),
            "valid_ratio": valid_ratio,
        }

    except Exception as e:
        return {
            "status": "failed",
            "scene": str(scene_path),
            "error": str(e),
        }

    finally:
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)


# ======================================================
# Temporal composite job
# ======================================================

def _parse_scene_date_token(path: Path):
    match = re.search(r"_(\d{8})T\d{6}_", path.name)
    if not match:
        return None
    token = match.group(1)
    return token[:4], token[4:6]


def _composite_files(files: List[Path], output_dir: Path, method: str = "median", output_name: Optional[str] = None):
    if not files:
        raise RuntimeError("No NDVI files provided for compositing")
    if method not in {"min", "median", "max"}:
        raise ValueError("Method must be one of: min, median, max")

    arrays = []
    reference_profile = None
    reference_shape = None
    reference_transform = None
    reference_crs = None

    for file in files:
        with rasterio.open(file) as src:
            data = src.read(1).astype(np.float32)

            if reference_profile is None:
                reference_profile = src.profile.copy()
                reference_shape = data.shape
                reference_transform = src.transform
                reference_crs = src.crs
            else:
                if data.shape != reference_shape:
                    raise ValueError(f"Shape mismatch: {file.name}. All NDVI files must have the same grid.")
                if src.transform != reference_transform or src.crs != reference_crs:
                    raise ValueError(f"Grid mismatch: {file.name}. All NDVI files must have the same CRS and transform.")

            arrays.append(data)

    stack = np.stack(arrays, axis=0)
    if method == "min":
        composite = np.nanmin(stack, axis=0)
    elif method == "median":
        composite = np.nanmedian(stack, axis=0)
    else:
        composite = np.nanmax(stack, axis=0)

    output_name = output_name or f"NDVI_30m_{method}_composite.tif"
    output_path = output_dir / output_name
    write_geotiff(
        composite,
        reference_profile,
        output_path,
        tags={"composite_method": method, "input_count": str(len(files)), "index": "NDVI"},
    )
    return {"status": "success", "method": method, "input_count": len(files), "output": str(output_path)}


def composite_by_aoi_month(
    ndvi_dir: str,
    output_dir: str,
    aoi_name: str,
    method: str = "median",
    year: Optional[int] = None,
    month: Optional[int] = None,
):
    ndvi_dir = Path(ndvi_dir)
    output_dir = Path(output_dir)
    aoi_slug = sanitize_slug(aoi_name)

    files = sorted(ndvi_dir.glob(f"*_{aoi_slug}_NDVI_30m_masked.tif"))
    if not files:
        raise RuntimeError(f"No NDVI files found in {ndvi_dir} for AOI={aoi_slug}")

    grouped_files = defaultdict(list)
    for file in files:
        ym = _parse_scene_date_token(file)
        if ym is None:
            continue
        y, m = ym
        if year is not None and int(y) != int(year):
            continue
        if month is not None and int(m) != int(month):
            continue
        grouped_files[(y, m)].append(file)

    if not grouped_files:
        raise RuntimeError("No NDVI files matched the requested AOI/month filters.")

    results = []
    for (y, m), month_files in sorted(grouped_files.items()):
        output_name = f"{aoi_slug}_NDVI_30m_{y}{m}_{method}_composite.tif"
        results.append(_composite_files(month_files, output_dir=output_dir, method=method, output_name=output_name))
    return results


def composite_all_methods(
    ndvi_dir: str,
    output_dir: str,
    aoi_name: str,
    year: Optional[int] = None,
    month: Optional[int] = None,
):
    results = []
    for method in ["min", "median", "max"]:
        results.extend(
            composite_by_aoi_month(
                ndvi_dir=ndvi_dir,
                output_dir=output_dir,
                aoi_name=aoi_name,
                method=method,
                year=year,
                month=month,
            )
        )
    return results


# ======================================================
# Local parallel mode
# ======================================================

def process_local_parallel(
    input_dir: str,
    output_dir: str,
    aoi_path: Optional[str],
    aoi_name: Optional[str],
    template_tif: Optional[str],
    use_strict_scl: bool,
    cloud_dilation_px: int,
    workers: int,
    overwrite: bool = False,
):
    from concurrent.futures import ProcessPoolExecutor, as_completed

    scenes = collect_scenes(Path(input_dir))

    if not scenes:
        raise RuntimeError("No .SAFE or .zip scenes found.")

    results = []

    with ProcessPoolExecutor(max_workers=workers) as executor:
        futures = [
            executor.submit(
                process_single_scene,
                str(scene),
                output_dir,
                aoi_path,
                aoi_name,
                template_tif,
                use_strict_scl,
                cloud_dilation_px,
                overwrite,
            )
            for scene in scenes
        ]

        for future in as_completed(futures):
            result = future.result()
            print(result)
            results.append(result)

    return results


# ======================================================
# Redis / RQ enqueue mode
# ======================================================

def enqueue_pipeline(
    input_dir: str,
    output_dir: str,
    aoi_path: Optional[str],
    aoi_name: Optional[str],
    template_tif: Optional[str],
    use_strict_scl: bool,
    cloud_dilation_px: int,
    redis_url: str,
    queue_name: str,
    overwrite: bool = False,
):
    from redis import Redis
    from rq import Queue

    redis_conn = Redis.from_url(redis_url)
    queue = Queue(queue_name, connection=redis_conn)

    scenes = collect_scenes(Path(input_dir))

    if not scenes:
        raise RuntimeError("No .SAFE or .zip scenes found.")

    jobs = []

    for scene in scenes:
        job = queue.enqueue(
            process_single_scene,
            str(scene),
            output_dir,
            aoi_path,
            aoi_name,
            template_tif,
            use_strict_scl,
            cloud_dilation_px,
            overwrite,
            job_timeout="3h",
            result_ttl=86400,
            failure_ttl=86400,
        )

        jobs.append(job.id)

    return {
        "status": "enqueued",
        "queue": queue_name,
        "scene_count": len(scenes),
        "job_ids": jobs,
    }


def enqueue_composite(
    ndvi_dir: str,
    output_dir: str,
    aoi_name: str,
    year: Optional[int],
    month: Optional[int],
    redis_url: str,
    queue_name: str,
):
    from redis import Redis
    from rq import Queue

    redis_conn = Redis.from_url(redis_url)
    queue = Queue(queue_name, connection=redis_conn)

    job = queue.enqueue(
        composite_all_methods,
        ndvi_dir,
        output_dir,
        aoi_name,
        year,
        month,
        job_timeout="2h",
        result_ttl=86400,
        failure_ttl=86400,
    )

    return {
        "status": "enqueued",
        "queue": queue_name,
        "job_id": job.id,
    }


# ======================================================
# CLI
# ======================================================

def main():
    parser = argparse.ArgumentParser(description="Sentinel-2 NDVI RQ Pipeline")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_process = subparsers.add_parser("process")
    p_process.add_argument("--input", required=True)
    p_process.add_argument("--output", required=True)
    p_process.add_argument("--aoi", default=None)
    p_process.add_argument("--aoi-name", default="aoi")
    p_process.add_argument("--template", default=None, help="Template GeoTIFF to match HLS grid")
    p_process.add_argument("--cloud-dilation-px", type=int, default=1)
    p_process.add_argument("--strict-scl", action="store_true", default=True)
    p_process.add_argument("--no-strict-scl", dest="strict_scl", action="store_false")
    p_process.add_argument("--workers", type=int, default=4)
    p_process.add_argument("--overwrite", action="store_true")

    p_composite = subparsers.add_parser("composite")
    p_composite.add_argument("--ndvi-dir", required=True)
    p_composite.add_argument("--output", required=True)
    p_composite.add_argument("--aoi-name", required=True)
    p_composite.add_argument("--year", type=int, default=None)
    p_composite.add_argument("--month", type=int, default=None)
    p_composite.add_argument("--method", choices=["min", "median", "max", "all"], default="all")

    p_enqueue = subparsers.add_parser("enqueue")
    p_enqueue.add_argument("--input", required=True)
    p_enqueue.add_argument("--output", required=True)
    p_enqueue.add_argument("--aoi", default=None)
    p_enqueue.add_argument("--aoi-name", default="aoi")
    p_enqueue.add_argument("--template", default=None, help="Template GeoTIFF to match HLS grid")
    p_enqueue.add_argument("--cloud-dilation-px", type=int, default=1)
    p_enqueue.add_argument("--strict-scl", action="store_true", default=True)
    p_enqueue.add_argument("--no-strict-scl", dest="strict_scl", action="store_false")
    p_enqueue.add_argument("--redis-url", default="redis://localhost:6379/0")
    p_enqueue.add_argument("--queue", default="s2-ndvi")
    p_enqueue.add_argument("--overwrite", action="store_true")

    p_enqueue_composite = subparsers.add_parser("enqueue-composite")
    p_enqueue_composite.add_argument("--ndvi-dir", required=True)
    p_enqueue_composite.add_argument("--output", required=True)
    p_enqueue_composite.add_argument("--aoi-name", required=True)
    p_enqueue_composite.add_argument("--year", type=int, default=None)
    p_enqueue_composite.add_argument("--month", type=int, default=None)
    p_enqueue_composite.add_argument("--redis-url", default="redis://localhost:6379/0")
    p_enqueue_composite.add_argument("--queue", default="s2-ndvi")

    args = parser.parse_args()

    if args.command == "process":
        result = process_local_parallel(
            input_dir=args.input,
            output_dir=args.output,
            aoi_path=args.aoi,
            aoi_name=args.aoi_name,
            template_tif=args.template,
            use_strict_scl=bool(args.strict_scl),
            cloud_dilation_px=int(args.cloud_dilation_px),
            workers=args.workers,
            overwrite=args.overwrite,
        )
        print(json.dumps(result, indent=2))

    elif args.command == "composite":
        if args.method == "all":
            result = composite_all_methods(
                args.ndvi_dir,
                args.output,
                args.aoi_name,
                args.year,
                args.month,
            )
        else:
            result = composite_by_aoi_month(
                args.ndvi_dir,
                args.output,
                args.aoi_name,
                args.method,
                args.year,
                args.month,
            )

        print(json.dumps(result, indent=2))

    elif args.command == "enqueue":
        result = enqueue_pipeline(
            input_dir=args.input,
            output_dir=args.output,
            aoi_path=args.aoi,
            aoi_name=args.aoi_name,
            template_tif=args.template,
            use_strict_scl=bool(args.strict_scl),
            cloud_dilation_px=int(args.cloud_dilation_px),
            redis_url=args.redis_url,
            queue_name=args.queue,
            overwrite=args.overwrite,
        )
        print(json.dumps(result, indent=2))

    elif args.command == "enqueue-composite":
        result = enqueue_composite(
            ndvi_dir=args.ndvi_dir,
            output_dir=args.output,
            aoi_name=args.aoi_name,
            year=args.year,
            month=args.month,
            redis_url=args.redis_url,
            queue_name=args.queue,
        )
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()