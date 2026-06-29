from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

import numpy as np
import rasterio
from rasterio.crs import CRS
from rasterio.io import MemoryFile
from rasterio.merge import merge
from rasterio.warp import Resampling, calculate_default_transform, reproject
from rasterio.mask import mask as rio_mask

from .utils import (
    iter_date_doy_dirs,
    normalize_aoi_names,
    normalize_workdir,
)
from .utils import sanitize_rasterio_profile_for_write


def _decode_hls_qa(qa_array: np.ndarray) -> np.ndarray:
    # HLS Fmask bits: 0=cirrus,1=cloud,2=adjacent,3=shadow,4=snow,5=water
    cirrus = (qa_array & 0b00000001) > 0
    cloud = (qa_array & 0b00000010) > 0
    adjacent = (qa_array & 0b00000100) > 0
    shadow = (qa_array & 0b00001000) > 0
    snow = (qa_array & 0b00010000) > 0
    water = (qa_array & 0b00100000) > 0
    return ~(cloud | shadow | adjacent | cirrus | snow | water)


def _qa_path_for(band_path: str) -> str:
    return re.sub(r"\.B\d{2}\.tif$", ".Fmask.tif", band_path)


def _load_aoi_geometries(
    *,
    shp_path: Path,
    aoi_names: List[str],
    district_field: str,
    dst_crs: CRS,
) -> Optional[List[Any]]:
    """District geometries for AOI names, reprojected to dst_crs."""
    try:
        import geopandas as gpd
    except ImportError:
        return None
    if not shp_path.exists() or not aoi_names:
        return None

    gdf = gpd.read_file(shp_path)
    if getattr(gdf, "empty", True):
        return None

    field = district_field if district_field in gdf.columns else None
    if field is None:
        for cand in ("district", "name", "NAME", "District", "DISTRICT"):
            if cand in gdf.columns:
                field = cand
                break
    if not field:
        return None

    wanted = {" ".join(str(x).strip().lower().split()) for x in aoi_names if str(x).strip()}
    if not wanted:
        return None
    gdf = gdf[
        gdf[field]
        .astype(str)
        .map(lambda v: " ".join(str(v).strip().lower().split()))
        .isin(wanted)
    ]
    if getattr(gdf, "empty", True):
        return None

    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:4326")
    try:
        gdf = gdf.to_crs(dst_crs)
    except Exception:
        return None

    geoms = [g for g in gdf.geometry if g is not None and not g.is_empty]
    return geoms or None


def _clip_mosaic_to_aoi(
    mosaic: np.ndarray,
    out_trans: Any,
    *,
    dst_crs: CRS,
    geoms: List[Any],
    band: str,
    date_doy: str,
    logger: Optional[Any],
) -> tuple[np.ndarray, Any]:
    """Crop merged mosaic to district geometries; keep full extent when disjoint."""
    h, w = int(mosaic.shape[1]), int(mosaic.shape[2])
    arr = mosaic[0] if mosaic.ndim == 3 else mosaic
    profile = {
        "driver": "GTiff",
        "crs": dst_crs,
        "transform": out_trans,
        "width": w,
        "height": h,
        "count": 1,
        "dtype": arr.dtype,
        "nodata": np.nan,
    }

    try:
        with MemoryFile() as mem:
            with mem.open(**profile) as ds:
                ds.write(arr, 1)
                clipped, clipped_transform = rio_mask(
                    ds,
                    geoms,
                    crop=True,
                    filled=True,
                    nodata=np.nan,
                )
    except Exception as e:
        if logger:
            logger.warning(
                f"mosaic AOI geometry clip failed band={band} date={date_doy}: {e}; "
                "keeping full mosaic extent"
            )
        return mosaic, out_trans

    if clipped.size == 0 or clipped.shape[1] <= 0 or clipped.shape[2] <= 0:
        if logger:
            logger.warning(
                f"mosaic AOI geometry clip empty band={band} date={date_doy}; "
                "keeping full mosaic extent"
            )
        return mosaic, out_trans

    return clipped, clipped_transform


@dataclass(frozen=True)
class MosaicConfig:
    sensor: str  # "S30" or "L30"
    workdir: str = "/app/data"
    # Optional: read Step-1 HLS/ECO tiles directly from the canonical downloads directories:
    #   <dir>/<YYYY>/HLS.<S30|L30>.<tile>.<YYYYDDD...>.v2.0.<band>.tif
    # If empty, mosaics are generated from staged layout under workdir:
    #   <workdir>/<S30|L30>/<YYYYDDD>/*.tif
    input_hls_dirs: List[str] = field(default_factory=list)
    outdir_root: str = ""  # default: <workdir>/<sensor>
    dst_epsg: int = 32750
    dst_res: float = 30.0
    reproject_threads: int = 2
    skip_if_exists: bool = True
    # When True and aoi_names is set, crop each daily mosaic to the WGS84 bbox of those
    # districts (same source as /api/districts?include_bbox=true + district.shp).
    clip_to_aoi: bool = True
    aoi_names: Optional[List[str]] = None
    district_shp: Optional[str] = None
    district_field: str = "district"


class HLSMosaicer:
    """
    Mosaics per-date HLS tiles (S30/L30) into band mosaics.
    """

    def __init__(self, *, logger: Optional[Any] = None):
        self.logger = logger

    def mosaic_band_date(self, *, band: str, date_doy: str, cfg: MosaicConfig) -> Optional[str]:
        workdir = normalize_workdir(cfg.workdir)
        sensor = cfg.sensor.upper()
        outdir_root = cfg.outdir_root or str(Path(workdir) / sensor)

        dst_crs = CRS.from_epsg(int(cfg.dst_epsg))
        dst_res = (float(cfg.dst_res), float(cfg.dst_res))

        # Input tiles:
        # - staged layout: <workdir>/<S30|L30>/<YYYYDDD>/*.tif
        # - canonical Step-1 download layout: <input_hls_dir>/<YYYY>/*.tif (flat)
        targets: List[Path] = []
        staged_dir = Path(workdir, sensor, date_doy)
        if staged_dir.exists():
            targets = list(staged_dir.glob(f"*{band}*.tif"))
        else:
            dirs = list(cfg.input_hls_dirs or [])
            if dirs:
                year = int(str(date_doy)[:4])
                pattern = f"HLS.{sensor}.*.{date_doy}*.{band}.tif"
                # Search across all provided roots
                for root in dirs:
                    year_dir = Path(str(root)) / str(year)
                    if year_dir.exists():
                        targets.extend(list(year_dir.glob(pattern)))
        if not targets:
            return None

        non_reflectance_bands: Set[str] = {"SAA", "SZA", "VAA", "VZA"}
        is_angular_band = band in non_reflectance_bands

        memfiles: List[MemoryFile] = []
        memory_datasets: List[rasterio.io.DatasetWriter] = []
        first_profile: Optional[dict] = None

        for p in targets:
            band_path = str(p)
            qa_path = _qa_path_for(band_path)

            if (not is_angular_band) and (not os.path.exists(qa_path)):
                continue

            try:
                with rasterio.open(band_path) as bsrc:
                    band_arr = bsrc.read(1).astype(np.float32) * bsrc.scales[0] + bsrc.offsets[0]

                    if not is_angular_band:
                        with rasterio.open(qa_path) as qsrc:
                            qa_arr = qsrc.read(1)
                        good = _decode_hls_qa(qa_arr)
                        band_arr[~good] = np.nan

                    dst_transform, dst_width, dst_height = calculate_default_transform(
                        bsrc.crs,
                        dst_crs,
                        bsrc.width,
                        bsrc.height,
                        *bsrc.bounds,
                        resolution=dst_res,
                    )
                    if int(dst_width) <= 0 or int(dst_height) <= 0:
                        if self.logger:
                            self.logger.warning(
                                f"mosaic skip (invalid reproj dims): {band_path} -> {dst_width}x{dst_height} bounds={bsrc.bounds}"
                            )
                        continue
                    dst_arr = np.full((dst_height, dst_width), np.nan, dtype=np.float32)

                    reproject(
                        source=band_arr,
                        destination=dst_arr,
                        src_transform=bsrc.transform,
                        src_crs=bsrc.crs,
                        dst_transform=dst_transform,
                        dst_crs=dst_crs,
                        resampling=Resampling.nearest,
                        src_nodata=np.nan,
                        dst_nodata=np.nan,
                        num_threads=int(cfg.reproject_threads),
                    )

                    profile = bsrc.profile.copy()
                    profile.update(
                        driver="GTiff",
                        crs=dst_crs,
                        transform=dst_transform,
                        width=dst_width,
                        height=dst_height,
                        dtype=rasterio.float32,
                        count=1,
                        nodata=np.nan,
                        compress="lzw",
                        tiled=True,
                        blockxsize=256,
                        blockysize=256,
                    )
                    try:
                        profile = sanitize_rasterio_profile_for_write(profile, context=f"mosaic memfile {band} {date_doy}")
                    except ValueError as e:
                        if self.logger:
                            self.logger.warning(f"mosaic skipping tile due to invalid profile: {band_path}: {e}")
                        continue

                    mf = MemoryFile()
                    ds = mf.open(**profile)
                    ds.write(dst_arr, 1)
                    memfiles.append(mf)
                    memory_datasets.append(ds)
                    if first_profile is None:
                        first_profile = profile.copy()
            except Exception as e:
                if self.logger:
                    self.logger.warning(f"mosaic error: {band_path}: {e}")
                continue

        if not memory_datasets or first_profile is None:
            return None

        mosaic, out_trans = merge(memory_datasets, resampling=Resampling.nearest, nodata=np.nan)
        if mosaic.shape[1] <= 0 or mosaic.shape[2] <= 0:
            if self.logger:
                self.logger.warning(f"mosaic produced empty output: band={band} date={date_doy} shape={mosaic.shape}")
            return None

        aoi_list = normalize_aoi_names(cfg.aoi_names)
        if cfg.clip_to_aoi and aoi_list:
            vshp = Path(str(cfg.district_shp)) if cfg.district_shp else Path(workdir) / "boundaries" / "administrative" / "district.shp"
            if not vshp.exists():
                fb = Path("/app/data/boundaries/administrative/district.shp")
                vshp = fb if fb.exists() else vshp
            geoms = _load_aoi_geometries(
                shp_path=vshp,
                aoi_names=aoi_list,
                district_field=str(cfg.district_field or "district"),
                dst_crs=dst_crs,
            )
            if geoms:
                try:
                    mosaic, out_trans = _clip_mosaic_to_aoi(
                        mosaic,
                        out_trans,
                        dst_crs=dst_crs,
                        geoms=geoms,
                        band=band,
                        date_doy=date_doy,
                        logger=self.logger,
                    )
                except Exception as e:
                    if self.logger:
                        self.logger.warning(
                            f"mosaic AOI clip failed band={band} date={date_doy}: {e}; "
                            "keeping full mosaic extent"
                        )
            else:
                if self.logger:
                    self.logger.warning(
                        f"mosaic AOI clip skipped (no geometry match) band={band} date={date_doy} "
                        f"aoi={aoi_list} shp={vshp}"
                    )

        first_profile.update(
            {
                "height": mosaic.shape[1],
                "width": mosaic.shape[2],
                "transform": out_trans,
                "count": 1,
            }
        )
        try:
            first_profile = sanitize_rasterio_profile_for_write(first_profile, context=f"mosaic output {band} {date_doy}")
        except ValueError as e:
            if self.logger:
                self.logger.warning(f"mosaic aborted (invalid output profile) band={band} date={date_doy}: {e}")
            return None

        # Derive output name from a representative tile
        first_name = os.path.basename(str(targets[0]))
        parts = first_name.split(".")
        clean_parts: List[str] = []
        for part in parts:
            if re.match(r"^T\d{2}[A-Z]{3}$", part):
                continue
            if re.match(r"^\d{7}T\d{6}$", part):
                part = part[:7]
            clean_parts.append(part)
        out_name = ".".join(clean_parts)

        year = int(date_doy[:4])
        out_dir = Path(outdir_root) / f"{year}"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / out_name

        if cfg.skip_if_exists and out_path.exists():
            return str(out_path)

        tmp_path = Path(str(out_path) + ".part")
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except Exception:
                pass
        with rasterio.open(tmp_path, "w", **first_profile) as dst:
            dst.write(mosaic[0], 1)
        os.replace(tmp_path, out_path)

        for ds in memory_datasets:
            ds.close()
        for mf in memfiles:
            mf.close()

        return str(out_path)

    def mosaic_year(self, *, sensor: str, year: int, cfg: Optional[MosaicConfig] = None) -> Dict[str, Any]:
        sensor_code = sensor.upper()
        if sensor_code in ("SENTINEL30", "S30"):
            sensor_code = "S30"
            bands = ["B04", "B03", "B08", "B11"]
        elif sensor_code in ("LANDSAT30", "L30"):
            sensor_code = "L30"
            bands = ["B04", "B03", "B05", "B06"]
        else:
            raise ValueError(f"Unsupported sensor for mosaics: {sensor}")

        cfg = cfg or MosaicConfig(sensor=sensor_code)
        workdir = normalize_workdir(cfg.workdir)
        # Prefer reading from canonical Step-1 downloads when configured.
        date_doys: List[str] = []
        dirs = list((cfg.input_hls_dirs or []) if cfg is not None else [])
        if dirs:
            toks: Set[str] = set()
            for root in dirs:
                year_dir = Path(str(root)) / str(int(year))
                if not year_dir.exists():
                    continue
                for p in year_dir.glob(f"HLS.{sensor_code}.*.tif"):
                    parts = p.name.split(".")
                    for part in parts:
                        if len(part) >= 7 and part[:7].isdigit():
                            toks.add(part[:7])
                            break
            date_doys = sorted(toks)
        else:
            root = Path(workdir) / sensor_code
            date_dirs = iter_date_doy_dirs(root, int(year))
            date_doys = [d.name for d in date_dirs]

        written = 0
        for dd in date_doys:
            for b in bands:
                out = self.mosaic_band_date(band=b, date_doy=dd, cfg=cfg)
                if out:
                    written += 1
        
        if not date_doys:
            if self.logger:
                self.logger.warning(
                    f"No date directories found for mosaic: sensor={sensor_code}, year={int(year)}, "
                    f"input_hls_dirs={list(cfg.input_hls_dirs or [])}. "
                    f"Check that Step 1 downloaded HLS data to the expected location."
                )
        elif written == 0:
            if self.logger:
                self.logger.warning(
                    f"No mosaic output was written: sensor={sensor_code}, year={int(year)}, "
                    f"date_dirs={len(date_doys)}. This may indicate invalid or incomplete HLS input files."
                )
        
        return {
            "sensor": sensor_code,
            "year": int(year),
            "date_dirs": len(date_doys),
            "written": written,
            "input_hls_dirs": list(cfg.input_hls_dirs or []),
        }



