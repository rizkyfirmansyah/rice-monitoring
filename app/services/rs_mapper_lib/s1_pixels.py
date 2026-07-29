from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd
import rasterio
from rasterio.features import rasterize
from rasterio.warp import Resampling, reproject

from app.services import config_store
from app.services.rice_mapper_lib.models import RiceMapperPaths, slugify_aoi
from .s1_validate import filter_readable_s1_tifs, resolve_s1_vv_vh_bands
from .utils import normalize_workdir


def _validate_template_tif(path: Path, *, context: str = "", logger: Optional[Any] = None) -> None:
    """Validate that a template GeoTIFF can actually be opened by GDAL/rasterio."""
    try:
        with rasterio.open(str(path)) as src:
            if src.width <= 0 or src.height <= 0:
                raise RuntimeError(
                    f"Template raster has invalid dimensions: {path} -> {src.width}x{src.height}"
                )
    except RuntimeError:
        raise
    except Exception as e:
        size = path.stat().st_size if path.exists() else -1
        raise RuntimeError(
            f"Template raster is not a valid GeoTIFF ({context}): {path} "
            f"(size={size} bytes, error={e}). "
            f"Re-create the template or provide a valid one via template_tif config."
        ) from e


def _parse_date_from_name(name: str) -> Optional[str]:
    """
    Try to extract YYYY-MM-DD from a Sentinel-1 filename.
    Example: S1A_IW_GRDH_1SDV_20250103T104141_... -> 2025-01-03
    """
    m = re.search(r"(20\d{2})(\d{2})(\d{2})", str(name))
    if not m:
        return None
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"


def _normalize_aoi_list(values: Optional[Iterable[str]]) -> List[str]:
    if not values:
        raw = config_store.get_str("BALI_AOI_NAMES", "Tabanan")
        values = [x.strip() for x in str(raw).split(",") if x.strip()]
    out: List[str] = []
    for v in values:
        s = str(v).strip()
        if not s:
            continue
        out.append(s)
    return out or ["Tabanan"]


def _build_aoi_masks(
    *,
    template_path: Path,
    aoi_names: List[str],
    district_shp: Optional[Path],
    district_field: str,
    logger: Optional[Any] = None,
) -> Dict[str, Dict[str, Any]]:
    """
    Build per-AOI masks aligned to the template grid.
    """
    with rasterio.open(str(template_path)) as src:
        tpl_crs = src.crs
        tpl_transform = src.transform
        tpl_height = src.height
        tpl_width = src.width

    geom_by_aoi: Dict[str, Any] = {}
    if district_shp and district_shp.exists():
        try:
            import geopandas as gpd

            gdf = gpd.read_file(district_shp)
            if gdf.crs is None:
                gdf = gdf.set_crs("EPSG:4326")
            gdf = gdf.to_crs(tpl_crs)
            if district_field in gdf.columns:
                name_map = {str(v).strip().lower(): v for v in gdf[district_field].unique() if str(v).strip()}
                for aoi in aoi_names:
                    key = str(aoi).strip().lower()
                    match = name_map.get(key)
                    if match is None:
                        continue
                    geom = gdf[gdf[district_field] == match].geometry.unary_union
                    geom_by_aoi[aoi] = geom
        except Exception as e:
            if logger:
                logger.warning(f"[rs_mapper_lib] s1_pixels: failed to read AOI shapes: {e}")

    masks: Dict[str, Dict[str, Any]] = {}
    for aoi in aoi_names:
        geom = geom_by_aoi.get(aoi)
        if geom is None:
            mask = np.ones((tpl_height, tpl_width), dtype=bool)
        else:
            mask = rasterize(
                [(geom, 1)],
                out_shape=(tpl_height, tpl_width),
                transform=tpl_transform,
                fill=0,
                dtype="uint8",
            ).astype(bool)
        rows, cols = np.where(mask)
        pixel_id = (rows.astype(np.int64) * int(tpl_width) + cols.astype(np.int64)).astype(np.int64)
        masks[aoi] = {
            "mask": mask,
            "rows": rows.astype(np.int32),
            "cols": cols.astype(np.int32),
            "pixel_id": pixel_id,
            "width": int(tpl_width),
            "height": int(tpl_height),
            "transform": tpl_transform,
            "crs": tpl_crs,
        }
    return masks


def _reproject_band_to_template(
    *,
    src: rasterio.io.DatasetReader,
    band_index: int,
    template_crs: Any,
    template_transform: Any,
    template_shape: Tuple[int, int],
    logger: Optional[Any] = None,
) -> np.ndarray:
    dst = np.full(template_shape, np.nan, dtype=np.float32)
    src_nodata = src.nodata if src.nodata is not None else np.nan
    try:
        reproject(
            source=rasterio.band(src, band_index),
            destination=dst,
            src_transform=src.transform,
            src_crs=src.crs,
            dst_transform=template_transform,
            dst_crs=template_crs,
            resampling=Resampling.nearest,
            src_nodata=src_nodata,
            dst_nodata=np.nan,
            num_threads=1,
        )
        return dst
    except TypeError:
        reproject(
            source=rasterio.band(src, band_index),
            destination=dst,
            src_transform=src.transform,
            src_crs=src.crs,
            dst_transform=template_transform,
            dst_crs=template_crs,
            resampling=Resampling.nearest,
            src_nodata=src_nodata,
            dst_nodata=np.nan,
        )
        return dst
    except Exception as warp_e:
        if logger:
            logger.warning(
                f"[rs_mapper_lib] s1_pixels: band warp failed band={band_index}; "
                f"retrying array read. error={warp_e}"
            )
        src_arr = src.read(band_index).astype("float32", copy=False)
        dst = np.full(template_shape, np.nan, dtype=np.float32)
        try:
            reproject(
                source=src_arr,
                destination=dst,
                src_transform=src.transform,
                src_crs=src.crs,
                dst_transform=template_transform,
                dst_crs=template_crs,
                src_nodata=src_nodata,
                dst_nodata=np.nan,
                resampling=Resampling.nearest,
                num_threads=1,
            )
        except TypeError:
            reproject(
                source=src_arr,
                destination=dst,
                src_transform=src.transform,
                src_crs=src.crs,
                dst_transform=template_transform,
                dst_crs=template_crs,
                src_nodata=src_nodata,
                dst_nodata=np.nan,
                resampling=Resampling.nearest,
            )
        return dst


@dataclass(frozen=True)
class S1PixelExtractionConfig:
    workdir: str = "/app/data"
    s1_input_dirs: Optional[List[str]] = None
    year: int = 2025
    aoi_names: Optional[List[str]] = None
    template_tif: Optional[str] = None
    district_shp: Optional[str] = None
    district_field: str = "district"
    results_dir: Optional[str] = None
    direction_default: str = "descending"
    zero_is_na: bool = True
    require_input: bool = True


class S1PixelExtractor:
    """
    Extract per-pixel S1 VV/VH values into a parquet dataset used by Step 3.
    """

    def __init__(self, *, logger: Optional[Any] = None):
        self.logger = logger

    def run(self, *, cfg: S1PixelExtractionConfig) -> Dict[str, Any]:
        workdir = normalize_workdir(cfg.workdir)
        base = Path(workdir)
        results_dir = Path(cfg.results_dir) if cfg.results_dir else (base / "results")
        template_path = Path(cfg.template_tif) if cfg.template_tif else (base / "boundaries" / "bali_10m_template.tif")
        district_shp = Path(cfg.district_shp) if cfg.district_shp else (base / "boundaries" / "administrative" / "district.shp")

        if not template_path.exists():
            raise RuntimeError(f"S1 extraction requires template raster: {template_path}")
        _validate_template_tif(template_path, context="s1_extraction", logger=self.logger)

        aoi_names = _normalize_aoi_list(cfg.aoi_names)
        masks = _build_aoi_masks(
            template_path=template_path,
            aoi_names=aoi_names,
            district_shp=district_shp,
            district_field=str(cfg.district_field or "district"),
            logger=self.logger,
        )

        s1_input_dirs: List[str] = []
        for d in cfg.s1_input_dirs or []:
            if d:
                s1_input_dirs.append(str(d))
        if not s1_input_dirs:
            s1_input_dirs.append(str(base / "intermediary" / "sentinel_downloads" / "s1"))
            legacy = base / "sentinel_downloads" / "s1"
            if legacy.exists():
                s1_input_dirs.append(str(legacy))

        s1_files: List[Path] = []
        for d in s1_input_dirs:
            year_dir = Path(str(d)) / str(int(cfg.year))
            if year_dir.exists():
                s1_files.extend(sorted(year_dir.glob("*.tif")))

        if not s1_files:
            msg = f"No S1 GeoTIFFs found for year={int(cfg.year)} under: {s1_input_dirs}"
            if cfg.require_input:
                raise RuntimeError(msg)
            if self.logger:
                self.logger.warning(f"[rs_mapper_lib] s1_pixels: {msg}")
            return {"ok": False, "reason": "no_s1_files", "inputs": s1_input_dirs}

        s1_files, rejected = filter_readable_s1_tifs(
            s1_files, logger=self.logger, context="s1_pixels"
        )
        if rejected and self.logger:
            self.logger.warning(
                f"[rs_mapper_lib] s1_pixels: {len(rejected)} unreadable S1 file(s) skipped "
                f"(re-download or re-process in Step 1). Examples: "
                + ", ".join(p.name for p, _ in rejected[:5])
            )
        if not s1_files:
            msg = (
                f"All {len(rejected)} S1 GeoTIFF(s) for year={int(cfg.year)} failed readability checks. "
                "Files are likely truncated (incomplete SNAP export or interrupted download). "
                "Re-run Step 1 for the affected products."
            )
            if cfg.require_input:
                raise RuntimeError(msg)
            return {"ok": False, "reason": "all_s1_unreadable", "rejected": len(rejected)}

        direction_default = str(cfg.direction_default or config_store.get_str("S1_DIRECTION_DEFAULT", "descending")).strip() or "descending"
        zero_is_na = cfg.zero_is_na if cfg.zero_is_na is not None else config_store.get_bool("BALI_ZERO_IS_NA", True)

        paths = RiceMapperPaths(base_dir=workdir, aoi_names=aoi_names)
        paths.ensure_dirs()

        total_written = 0
        outputs: Dict[str, List[str]] = {slugify_aoi([a]): [] for a in aoi_names}

        skipped_scenes = 0
        for tif_path in s1_files:
            date_str = _parse_date_from_name(tif_path.name)
            if not date_str:
                ts = datetime.utcfromtimestamp(tif_path.stat().st_mtime)
                date_str = ts.strftime("%Y-%m-%d")

            try:
                with rasterio.open(str(tif_path)) as src:
                    if src.count < 2:
                        raise RuntimeError(f"missing VH/VV bands (count={src.count})")
                    vv_band, vh_band = resolve_s1_vv_vh_bands(src.descriptions)
                    if self.logger:
                        self.logger.info(
                            f"[rs_mapper_lib] s1_pixels: {tif_path.name} band_map "
                            f"VV={vv_band} VH={vh_band} "
                            f"(desc1={src.descriptions[0]!r}, desc2={src.descriptions[1]!r})"
                        )
                    template_meta = next(iter(masks.values()))
                    tpl_crs = template_meta["crs"]
                    tpl_transform = template_meta["transform"]
                    tpl_shape = (template_meta["height"], template_meta["width"])

                    vv = _reproject_band_to_template(
                        src=src,
                        band_index=vv_band,
                        template_crs=tpl_crs,
                        template_transform=tpl_transform,
                        template_shape=tpl_shape,
                        logger=self.logger,
                    )
                    vh = _reproject_band_to_template(
                        src=src,
                        band_index=vh_band,
                        template_crs=tpl_crs,
                        template_transform=tpl_transform,
                        template_shape=tpl_shape,
                        logger=self.logger,
                    )
            except Exception as e:
                skipped_scenes += 1
                if self.logger:
                    self.logger.warning(
                        f"[rs_mapper_lib] s1_pixels: skipping {tif_path.name}: {e}"
                    )
                continue

            if zero_is_na:
                vh = np.where(vh == 0, np.nan, vh)
                vv = np.where(vv == 0, np.nan, vv)

            for aoi in aoi_names:
                meta = masks[aoi]
                rows = meta["rows"]
                cols = meta["cols"]
                pid = meta["pixel_id"]

                vv_vals = vv[rows, cols].astype("float32")
                vh_vals = vh[rows, cols].astype("float32")

                df = pd.DataFrame(
                    {
                        "pixel_id": pid,
                        "direction": direction_default,
                        "date": date_str,
                        "VV": vv_vals,
                        "VH": vh_vals,
                        "row": rows,
                        "col": cols,
                        "subprov_name": str(aoi),
                    }
                )

                slug = slugify_aoi([aoi])
                out_dir = results_dir / f"s1_pixels_{slug}_ds" / f"{date_str}"
                out_dir.mkdir(parents=True, exist_ok=True)
                out_path = out_dir / f"{tif_path.stem}_{slug}.parquet"
                df.to_parquet(out_path, index=False)
                outputs[slug].append(str(out_path))
                total_written += 1

                if self.logger:
                    self.logger.info(
                        f"[rs_mapper_lib] s1_pixels: wrote {out_path} rows={len(df)} date={date_str}"
                    )

        if total_written == 0 and cfg.require_input:
            raise RuntimeError(
                "S1 pixel extraction produced no outputs (all scenes skipped or unreadable). "
                "Check Step-1 SNAP GeoTIFFs under sentinel_downloads/s1/."
            )

        return {
            "ok": total_written > 0,
            "year": int(cfg.year),
            "aoi": aoi_names,
            "outputs": outputs,
            "files_written": total_written,
            "skipped_scenes": skipped_scenes,
            "rejected_unreadable": len(rejected),
        }
