from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np
import rasterio
from rasterio.coords import BoundingBox
from rasterio.enums import Resampling
from rasterio.errors import RasterioError
from rasterio.warp import reproject, transform_bounds

from .paths import RiceMapperPaths
from app.services import config_store

std_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReprojectS1Config:
    paths: RiceMapperPaths
    in_dir: Optional[str] = None
    out_dir: Optional[str] = None
    template_tif: Optional[str] = None
    src_nodata: float = -9999.0
    dst_nodata: float = -9999.0
    resampling: str = "bilinear"
    # When set (e.g. from Step-1 TIME_BOUNDS), fixes .../s1/<year>/ selection and disables "latest year" fallback.
    data_year: Optional[int] = None


@dataclass(frozen=True)
class ExtractVVVHConfig:
    paths: RiceMapperPaths
    in_dir: Optional[str] = None
    out_vv_dir: Optional[str] = None
    out_vh_dir: Optional[str] = None
    nodata: float = -9999.0
    data_year: Optional[int] = None


def _all_tifs(root: Path):
    return sorted([*root.glob("*.tif"), *root.glob("*.TIF")])


def _dir_has_s1_geotiffs(path: Path) -> bool:
    return bool(_all_tifs(path))


def resolve_s1_geotiff_input_dir(
    base_s1_dir: Path,
    preferred_year: Optional[int] = None,
) -> tuple[Optional[Path], str]:
    """
    Locate Step-1 S1 raw GeoTIFF folder under .../sentinel_downloads/s1.

    Prefer <base>/<year>/ when it contains *.tif; otherwise scan numeric year
    subdirs (preferred year first, then newest). Returns (path, reason).
    """
    base = Path(base_s1_dir)
    if not base.exists():
        return None, "missing"

    pref = int(preferred_year) if preferred_year is not None else None
    if pref is not None:
        year_dir = base / str(pref)
        if _dir_has_s1_geotiffs(year_dir):
            return year_dir, f"year={pref}"

    year_subdirs = [p for p in base.iterdir() if p.is_dir() and p.name.isdigit()]
    if pref is not None:
        year_subdirs.sort(
            key=lambda p: (p.name != str(pref), -int(p.name)),
        )
    else:
        year_subdirs.sort(key=lambda p: int(p.name), reverse=True)
    for cand in year_subdirs:
        if _dir_has_s1_geotiffs(cand):
            return cand, f"year_subdir={cand.name}"

    if _dir_has_s1_geotiffs(base):
        return base, "base_dir"
    return None, "not_found"


def _s1_zip_hint(base_s1_dir: Path, preferred_year: Optional[int] = None) -> str:
    base = Path(base_s1_dir)
    if not base.exists():
        return ""
    search_roots = [base]
    if preferred_year is not None:
        yd = base / str(int(preferred_year))
        if yd.exists():
            search_roots.insert(0, yd)
    zips: list[Path] = []
    for root in search_roots:
        zips.extend(sorted(root.glob("*.zip")))
    if not zips:
        return ""
    return (
        f" Found {len(zips)} S1 .zip file(s) under {base} but no .tif — "
        "Step 1 SNAP processing may have failed (check GPT_EXE / worker-sentinel logs)."
    )


def _resolve_resampling(name: str) -> Resampling:
    n = str(name or "bilinear").lower().strip()
    return {
        "nearest": Resampling.nearest,
        "bilinear": Resampling.bilinear,
        "cubic": Resampling.cubic,
        "average": Resampling.average,
    }.get(n, Resampling.bilinear)


def _validate_s1_raw_for_reproject(src_path: Path, src: Any, *, min_bands: int = 2) -> None:
    """
    Fail fast before GDAL warp when Step-1 (or pinned) S1 GeoTIFFs are unusable:
    missing CRS, invalid shape, degenerate geotransform, or fewer than min_bands (VH+VV).
    """
    if src.width <= 0 or src.height <= 0:
        raise ValueError(
            f"invalid dimensions {src.width}x{src.height} (expected positive width/height)"
        )
    if src.crs is None:
        raise ValueError("missing CRS — raster is not georeferenced; cannot warp to template")
    if int(src.count) < int(min_bands):
        raise ValueError(
            f"expected at least {min_bands} bands (VH=1, VV=2 in dB stack), found {src.count} — "
            "wrong product type or incomplete export"
        )
    tf = src.transform
    for name, v in (("a", tf.a), ("b", tf.b), ("c", tf.c), ("d", tf.d), ("e", tf.e), ("f", tf.f)):
        if not math.isfinite(float(v)):
            raise ValueError(f"non-finite geotransform coefficient {name}={v!r}")
    # Degenerate pixel size (common for corrupt sidecar / wrong driver)
    if abs(float(tf.a)) < 1e-12 and abs(float(tf.e)) < 1e-12:
        raise ValueError("degenerate geotransform (near-zero pixel width/height)")


def _rect_intersection_area(a: BoundingBox, b: BoundingBox) -> float:
    left = max(float(a.left), float(b.left))
    right = min(float(a.right), float(b.right))
    bottom = max(float(a.bottom), float(b.bottom))
    top = min(float(a.top), float(b.top))
    if right <= left or top <= bottom:
        return 0.0
    return float(right - left) * float(top - bottom)


def _rect_area(bb: BoundingBox) -> float:
    w = max(0.0, float(bb.right) - float(bb.left))
    h = max(0.0, float(bb.top) - float(bb.bottom))
    return w * h


def reproject_s1_to_template(*, cfg: ReprojectS1Config, logger: Optional[Any] = None) -> Dict[str, Any]:
    """
    Reference equivalent of submit_reprojection_S1A.sh:
    reproject raw S1 tifs to template grid/extent.
    """
    log = logger or std_logger
    paths = cfg.paths
    paths.ensure_dirs()

    explicit_year = cfg.data_year is not None
    year = int(cfg.data_year) if explicit_year else int(config_store.get_int("DATA_YEAR", 2024))
    in_dir = Path(cfg.in_dir) if cfg.in_dir else Path(config_store.get_str("BALI_S1_RAW_DIR", str(paths.s1a_dir / str(year))))
    # When data_year is explicit (pinned from Step-1), prefer canonical year-specific output
    # to avoid stale global BALI_S1_DIR values (e.g., 2024_utm_grid_template reused in 2025 run).
    if cfg.out_dir:
        out_dir = Path(cfg.out_dir)
    elif explicit_year:
        out_dir = paths.s1a_dir / f"{year}_utm_grid_template"
    else:
        out_dir = Path(config_store.get_str("BALI_S1_DIR", str(paths.s1a_dir / f"{year}_utm_grid_template")))
    tpl = Path(cfg.template_tif) if cfg.template_tif else Path(config_store.get_str("BALI_TEMPLATE_TIF", str(paths.template_tif)))
    out_dir.mkdir(parents=True, exist_ok=True)

    if not in_dir.exists():
        # Fallback to common Step-1 download locations.
        fallback_dirs = [
            paths.sentinel_downloads_dir / "s1",
            paths.base / "intermediary" / "sentinel_downloads" / "s1",
            paths.base / "sentinel_downloads" / "s1",
            Path("/app/data/intermediary/sentinel_downloads/s1"),
            Path("/app/data/sentinel_downloads/s1"),
        ]
        found = next((p for p in fallback_dirs if p.exists()), None)
        if found is not None:
            in_dir = found
        else:
            raise FileNotFoundError(f"S1 raw input directory not found: {in_dir}")
    if not tpl.exists():
        raise FileNotFoundError(f"Template tif not found: {tpl}")

    inputs = _all_tifs(in_dir)
    if not inputs:
        resolved, how = resolve_s1_geotiff_input_dir(in_dir, preferred_year=year if explicit_year else None)
        if resolved is not None and resolved != in_dir:
            log.info(
                f"[rice_mapper_lib] s1_reproject: resolved S1 input {in_dir} -> {resolved} ({how})"
            )
            in_dir = resolved
            inputs = _all_tifs(in_dir)

    if not inputs:
        # If raw directory contains year subdirectories, prefer DATA_YEAR / cfg.data_year folder.
        year_dir = in_dir / str(year)
        if year_dir.exists() and year_dir != in_dir:
            cand = _all_tifs(year_dir)
            if cand:
                inputs = cand
                in_dir = year_dir
        if not inputs and not explicit_year:
            # Legacy: no explicit year from Step-1 — use latest numeric subdir that contains tifs.
            year_subdirs = sorted([p for p in in_dir.iterdir() if p.is_dir() and p.name.isdigit()])
            for cand_dir in reversed(year_subdirs):
                cand = _all_tifs(cand_dir)
                if cand:
                    inputs = cand
                    in_dir = cand_dir
                    break
        if not inputs and explicit_year:
            digit_dirs = sorted(
                [p.name for p in in_dir.iterdir() if p.is_dir() and p.name.isdigit()],
                key=lambda x: int(x),
            )
            base_for_hint = in_dir.parent if in_dir.name.isdigit() else in_dir
            raise FileNotFoundError(
                f"No S1 GeoTIFFs for data_year={year} under {in_dir}. "
                f"Numeric year subdirs present: {digit_dirs}."
                f"{_s1_zip_hint(base_for_hint, preferred_year=year)} "
                "Align Step-1 TIME_BOUNDS/YEARS with downloaded data, re-run Step 1 for S1, "
                "or clear stray empty year folders."
            )
    if not inputs:
        raise FileNotFoundError(f"No tif files found in S1 raw input directory: {in_dir}")

    with rasterio.open(tpl) as t:
        dst_crs = t.crs
        dst_transform = t.transform
        dst_h, dst_w = t.height, t.width
        dst_profile = t.profile.copy()
        tpl_bounds = t.bounds

    rs = _resolve_resampling(cfg.resampling)
    processed = 0
    skipped = 0
    failed = 0
    failed_files = []
    # Robust default for production queues: skip irrecoverably broken S1 scenes and continue.
    # Set S1_REPROJECT_FAIL_ON_SCENE_ERROR=true to keep strict fail-fast behavior.
    fail_on_scene_error = bool(
        config_store.get_bool("S1_REPROJECT_FAIL_ON_SCENE_ERROR", False)
    )
    for src_path in inputs:
        out_path = out_dir / src_path.name
        if out_path.exists():
            skipped += 1
            continue
        try:
            with rasterio.open(src_path) as src:
                try:
                    _validate_s1_raw_for_reproject(src_path, src)
                except ValueError as ve:
                    raise ValueError(
                        f"S1 raw raster failed validation (check Step-1 / pinned S1 directory): "
                        f"{src_path} — {ve}"
                    ) from ve
                src_bounds_dst = None
                try:
                    src_bounds_dst = transform_bounds(
                        src.crs, dst_crs, *src.bounds, densify_pts=21
                    )
                except Exception:
                    # Keep None and proceed; warp itself may still work for some unusual transforms.
                    src_bounds_dst = None
                if src_bounds_dst is not None:
                    src_bb = BoundingBox(*src_bounds_dst)
                    ov_area = _rect_intersection_area(src_bb, tpl_bounds)
                    tpl_area = _rect_area(tpl_bounds)
                    src_area = _rect_area(src_bb)
                    ov_tpl_pct = (100.0 * ov_area / tpl_area) if tpl_area > 0 else 0.0
                    ov_src_pct = (100.0 * ov_area / src_area) if src_area > 0 else 0.0
                    if ov_area <= 0.0:
                        skipped += 1
                        log.warning(
                            f"[rice_mapper_lib] s1_reproject: skipping {src_path.name} "
                            "because transformed source bounds do not intersect template bounds "
                            f"(src_in_tpl_crs={src_bb}, template={tpl_bounds})."
                        )
                        continue
                else:
                    ov_tpl_pct = -1.0
                    ov_src_pct = -1.0
                nb = int(src.count)
                log.info(
                    f"[rice_mapper_lib] s1_reproject: warping {src_path.name} "
                    f"shape={src.width}x{src.height} bands={nb} crs={src.crs} "
                    f"-> template {dst_w}x{dst_h} "
                    f"overlap(template={ov_tpl_pct:.2f}%, source={ov_src_pct:.2f}%)"
                )
                # Reproject into on-disk bands instead of one huge (bands,H,W) array.
                # Full in-memory destination often triggers GDAL "Chunk and warp failed"
                # on large templates (10 m AOI grids) or under container memory limits.
                prof = dst_profile.copy()
                prof.update(
                    count=nb,
                    dtype="float32",
                    nodata=float(cfg.dst_nodata),
                    compress="LZW",
                    tiled=True,
                    BIGTIFF="YES",
                )
                try:
                    with rasterio.open(out_path, "w", **prof) as dstf:
                        for b in range(1, nb + 1):
                            try:
                                try:
                                    reproject(
                                        source=rasterio.band(src, b),
                                        destination=rasterio.band(dstf, b),
                                        src_transform=src.transform,
                                        src_crs=src.crs,
                                        dst_transform=dst_transform,
                                        dst_crs=dst_crs,
                                        src_nodata=src.nodata
                                        if src.nodata is not None
                                        else float(cfg.src_nodata),
                                        dst_nodata=float(cfg.dst_nodata),
                                        resampling=rs,
                                        num_threads=1,
                                    )
                                except TypeError:
                                    reproject(
                                        source=rasterio.band(src, b),
                                        destination=rasterio.band(dstf, b),
                                        src_transform=src.transform,
                                        src_crs=src.crs,
                                        dst_transform=dst_transform,
                                        dst_crs=dst_crs,
                                        src_nodata=src.nodata
                                        if src.nodata is not None
                                        else float(cfg.src_nodata),
                                        dst_nodata=float(cfg.dst_nodata),
                                        resampling=rs,
                                    )
                            except Exception as warp_e:
                                # Fallback path for malformed/quirky TIFF tags where GDAL band-based
                                # ChunkAndWarp fails (e.g. SamplesPerPixel/ExtraSamples warnings).
                                # Read source band into memory and reproject from ndarray instead.
                                log.warning(
                                    "[rice_mapper_lib] s1_reproject: direct band warp failed for "
                                    f"{src_path.name} band={b}/{nb}; retrying array-based warp. "
                                    f"error={warp_e}"
                                )
                                try:
                                    src_arr = src.read(b).astype("float32", copy=False)
                                    src_arr = np.where(
                                        np.isfinite(src_arr),
                                        src_arr,
                                        float(cfg.src_nodata),
                                    )
                                    try:
                                        reproject(
                                            source=src_arr,
                                            destination=rasterio.band(dstf, b),
                                            src_transform=src.transform,
                                            src_crs=src.crs,
                                            dst_transform=dst_transform,
                                            dst_crs=dst_crs,
                                            src_nodata=src.nodata
                                            if src.nodata is not None
                                            else float(cfg.src_nodata),
                                            dst_nodata=float(cfg.dst_nodata),
                                            resampling=rs,
                                            num_threads=1,
                                        )
                                    except TypeError:
                                        reproject(
                                            source=src_arr,
                                            destination=rasterio.band(dstf, b),
                                            src_transform=src.transform,
                                            src_crs=src.crs,
                                            dst_transform=dst_transform,
                                            dst_crs=dst_crs,
                                            src_nodata=src.nodata
                                            if src.nodata is not None
                                            else float(cfg.src_nodata),
                                            dst_nodata=float(cfg.dst_nodata),
                                            resampling=rs,
                                        )
                                except Exception as warp_e2:
                                    raise RuntimeError(
                                        "S1 GDAL warp failed for "
                                        f"{src_path} (output band {b}/{nb}). "
                                        f"direct={warp_e}; array_fallback={warp_e2}"
                                    ) from warp_e2
                except RuntimeError:
                    raise
                except Exception as w_e:
                    raise RuntimeError(
                        f"S1 reproject: failed writing output GeoTIFF {out_path}: {w_e}"
                    ) from w_e
        except Exception as e:
            msg = (
                f"S1 reproject failed for {src_path}: {e}. "
                "Likely corrupt/unsupported TIFF blocks or malformed internal tags."
            )
            if fail_on_scene_error:
                raise RuntimeError(msg) from e
            failed += 1
            failed_files.append({"file": str(src_path), "error": str(e)})
            log.warning(f"[rice_mapper_lib] s1_reproject: skipping broken scene. {msg}")
            continue
        processed += 1
    if failed > 0:
        log.warning(
            f"[rice_mapper_lib] s1_reproject: completed with broken scenes skipped: failed={failed} "
            f"(set S1_REPROJECT_FAIL_ON_SCENE_ERROR=true to fail-fast)."
        )
    log.info(
        f"[rice_mapper_lib] s1_reproject: in={in_dir} out={out_dir} "
        f"processed={processed} skipped={skipped} failed={failed}"
    )
    return {
        "in_dir": str(in_dir),
        "out_dir": str(out_dir),
        "processed": processed,
        "skipped": skipped,
        "failed": failed,
        "failed_files": failed_files,
    }


def extract_vv_vh_regrid(*, cfg: ExtractVVVHConfig, logger: Optional[Any] = None) -> Dict[str, Any]:
    """
    Reference equivalent of submit_extract_VV_VH_regrid.sh:
    extract band 2->VV and band 1->VH to dedicated folders.
    see here: https://github.com/csiro/wri-rice-mapper/blob/main/scripts/slurm/submit_extract_VV_VH_regrid.sh
    """
    log = logger or std_logger
    paths = cfg.paths
    paths.ensure_dirs()

    year = int(cfg.data_year) if cfg.data_year is not None else int(config_store.get_int("DATA_YEAR", 2024))
    explicit_year = cfg.data_year is not None
    if cfg.in_dir:
        in_dir = Path(cfg.in_dir)
    elif explicit_year:
        in_dir = paths.s1a_dir / f"{year}_utm_grid_template"
    else:
        in_dir = Path(config_store.get_str("BALI_S1_DIR", str(paths.s1a_dir / f"{year}_utm_grid_template")))
    out_vv = Path(cfg.out_vv_dir) if cfg.out_vv_dir else Path(config_store.get_str("BALI_VV_DIR", str(in_dir / "VV")))
    out_vh = Path(cfg.out_vh_dir) if cfg.out_vh_dir else Path(config_store.get_str("BALI_VH_DIR", str(in_dir / "VH")))
    out_vv.mkdir(parents=True, exist_ok=True)
    out_vh.mkdir(parents=True, exist_ok=True)

    if not in_dir.exists():
        raise FileNotFoundError(f"S1 regridded input directory not found: {in_dir}")

    inputs = [p for p in _all_tifs(in_dir) if p.parent.resolve() == in_dir.resolve() and not p.name.endswith("_VV.tif") and not p.name.endswith("_VH.tif")]
    if not inputs:
        raise FileNotFoundError(f"No source tif files found in S1 regridded directory: {in_dir}")

    processed = 0
    skipped = 0
    for f in inputs:
        stem = f.stem
        out_vv_file = out_vv / f"{stem}_VV.tif"
        out_vh_file = out_vh / f"{stem}_VH.tif"
        if out_vv_file.exists() and out_vh_file.exists():
            skipped += 1
            continue
        with rasterio.open(f) as src:
            if src.count < 2:
                continue
            desc1 = (src.descriptions[0] or "").strip().lower() if src.count >= 1 else ""
            desc2 = (src.descriptions[1] or "").strip().lower() if src.count >= 2 else ""
            # Default legacy mapping used in earlier pipeline exports: band2=VV, band1=VH.
            vv_band = 2
            vh_band = 1
            # Auto-detect when source metadata explicitly labels bands (common in Step-1 outputs).
            if "vv" in desc1 and "vh" in desc2:
                vv_band = 1
                vh_band = 2
            elif "vh" in desc1 and "vv" in desc2:
                vv_band = 2
                vh_band = 1
            log.info(
                f"[rice_mapper_lib] s1_extract_vvvh: {f.name} band_map VV={vv_band} VH={vh_band} "
                f"(desc1={src.descriptions[0]!r}, desc2={src.descriptions[1]!r})"
            )
            prof = src.profile.copy()
            prof.update(count=1, dtype="float32", nodata=float(cfg.nodata), compress="LZW", tiled=True, BIGTIFF="YES")

            if not out_vv_file.exists():
                vv = src.read(vv_band).astype("float32")
                with rasterio.open(out_vv_file, "w", **prof) as dst:
                    dst.write(vv, 1)
                    dst.set_band_description(1, "VV (dB)")
            if not out_vh_file.exists():
                vh = src.read(vh_band).astype("float32")
                with rasterio.open(out_vh_file, "w", **prof) as dst:
                    dst.write(vh, 1)
                    dst.set_band_description(1, "VH (dB)")
        processed += 1

    log.info(f"[rice_mapper_lib] s1_extract_vvvh: in={in_dir} vv={out_vv} vh={out_vh} processed={processed} skipped={skipped}")
    return {"in_dir": str(in_dir), "vv_dir": str(out_vv), "vh_dir": str(out_vh), "processed": processed, "skipped": skipped}

