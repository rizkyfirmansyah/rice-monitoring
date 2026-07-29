from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd
import rasterio
from rasterio.features import rasterize
from rasterio.warp import Resampling, reproject

from app.services import config_store
from app.services.rice_mapper_lib.models import RiceMapperPaths, slugify_aoi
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


def _extract_doy(name: str) -> int:
    m = re.search(r"doy(\d{3})", str(name))
    if not m:
        return -1
    return int(m.group(1))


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
                logger.warning(f"[rs_mapper_lib] feature_parquet: failed to read AOI shapes: {e}")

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
            "rows": rows.astype(np.int32),
            "cols": cols.astype(np.int32),
            "pixel_id": pixel_id,
            "width": int(tpl_width),
            "height": int(tpl_height),
            "transform": tpl_transform,
            "crs": tpl_crs,
        }
    return masks


def _reproject_to_template(
    *,
    src: rasterio.io.DatasetReader,
    template_crs: Any,
    template_transform: Any,
    template_shape: Tuple[int, int],
) -> np.ndarray:
    dst = np.full(template_shape, np.nan, dtype=np.float32)
    reproject(
        source=rasterio.band(src, 1),
        destination=dst,
        src_transform=src.transform,
        src_crs=src.crs,
        dst_transform=template_transform,
        dst_crs=template_crs,
        resampling=Resampling.nearest,
        src_nodata=src.nodata,
        dst_nodata=np.nan,
    )
    return dst


@dataclass(frozen=True)
class FeatureParquetConfig:
    workdir: str = "/app/data"
    year: int = 2025
    aoi_names: Optional[List[str]] = None
    template_tif: Optional[str] = None
    district_shp: Optional[str] = None
    district_field: str = "district"
    mosaic_dir: Optional[str] = None
    frequency: int = 30
    outdir: Optional[str] = None
    require_inputs: bool = True


class FeatureParquetGenerator:
    """
    Generate NDVI/LSWI parquet features from merged rasters.
    """

    def __init__(self, *, logger: Optional[Any] = None):
        self.logger = logger

    def run(self, *, cfg: FeatureParquetConfig) -> Dict[str, Any]:
        workdir = normalize_workdir(cfg.workdir)
        base = Path(workdir)
        template_path = Path(cfg.template_tif) if cfg.template_tif else (base / "boundaries" / "bali_10m_template.tif")
        district_shp = Path(cfg.district_shp) if cfg.district_shp else (base / "boundaries" / "administrative" / "district.shp")
        mosaic_root = Path(cfg.mosaic_dir) if cfg.mosaic_dir else (base / "intermediary" / "mosaic_imageries")
        if not mosaic_root.exists() and (base / "mosaic_imageries").exists():
            mosaic_root = base / "mosaic_imageries"
        if not template_path.exists():
            raise RuntimeError(f"Feature parquet generation requires template raster: {template_path}")
        _validate_template_tif(template_path, context="feature_parquet", logger=self.logger)

        aoi_names = _normalize_aoi_list(cfg.aoi_names)
        masks = _build_aoi_masks(
            template_path=template_path,
            aoi_names=aoi_names,
            district_shp=district_shp,
            district_field=str(cfg.district_field or "district"),
            logger=self.logger,
        )

        freq_dir = mosaic_root / f"{int(cfg.frequency)}day"
        overlap_dir = mosaic_root / f"overlap_{int(cfg.frequency) * 2}day"
        search_dirs = [d for d in [freq_dir, overlap_dir] if d.exists()]

        if not search_dirs:
            msg = f"No mosaic output directories found under {mosaic_root}"
            if cfg.require_inputs:
                raise RuntimeError(msg)
            if self.logger:
                self.logger.warning(f"[rs_mapper_lib] feature_parquet: {msg}")
            return {"ok": False, "reason": "no_mosaic_dirs"}

        def _collect(index_name: str) -> List[Path]:
            files: List[Path] = []
            for root in search_dirs:
                files.extend(root.glob(f"merged_{index_name.upper()}_{int(cfg.year)}_doy*.tif"))
            files = sorted(files, key=lambda p: _extract_doy(p.name))
            return files

        ndvi_files = _collect("NDVI")
        lswi_files = _collect("LSWI")

        if cfg.require_inputs and (not ndvi_files or not lswi_files):
            raise RuntimeError(
                f"Missing merged rasters for year={int(cfg.year)}: "
                f"NDVI files={len(ndvi_files)}, LSWI files={len(lswi_files)}"
            )

        paths = RiceMapperPaths(base_dir=workdir, aoi_names=aoi_names)
        paths.ensure_dirs()

        outputs: Dict[str, Dict[str, str]] = {}

        for index_name, files in (("ndvi", ndvi_files), ("lswi", lswi_files)):
            if not files:
                continue

            for aoi in aoi_names:
                meta = masks[aoi]
                rows = meta["rows"]
                cols = meta["cols"]
                pixel_id = meta["pixel_id"]

                bands: List[np.ndarray] = []
                for fp in files:
                    with rasterio.open(str(fp)) as src:
                        arr = _reproject_to_template(
                            src=src,
                            template_crs=meta["crs"],
                            template_transform=meta["transform"],
                            template_shape=(meta["height"], meta["width"]),
                        )
                    vals = arr[rows, cols].astype("float32")
                    bands.append(vals)

                if not bands:
                    continue

                data = {"pixel_id": pixel_id}
                for i, vals in enumerate(bands, start=1):
                    data[f"{index_name}_b{i:02d}"] = vals

                df = pd.DataFrame(data)
                slug = slugify_aoi([aoi])
                out_path = (paths.ndvi_dir if index_name == "ndvi" else paths.lswi_dir) / f"{slug}_{index_name}.parquet"
                out_path.parent.mkdir(parents=True, exist_ok=True)
                df.to_parquet(out_path, index=False)
                outputs.setdefault(slug, {})[index_name] = str(out_path)

                if self.logger:
                    self.logger.info(
                        f"[rs_mapper_lib] feature_parquet: wrote {out_path} rows={len(df)} bands={len(bands)}"
                    )

        return {"ok": True, "year": int(cfg.year), "aoi": aoi_names, "outputs": outputs}
