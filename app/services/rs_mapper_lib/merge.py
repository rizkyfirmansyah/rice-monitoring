from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .utils import normalize_workdir, sanitize_rasterio_profile_for_write


@dataclass(frozen=True)
class MergeConfig:
    workdir: str = "/app/data"
    year: int = 2024
    frequency: int = 30
    overlap: bool = False
    # Canonical output root for Step 2 products.
    # Final products are written to: <workdir>/<outdir>/<frequency>day/*.tif
    outdir: str = "mosaic_imageries"
    index: str = "NDVI"
    enable_gpu: bool = False  # reserved; CPU-only merge is the default in this refactor


class MergeService:
    """
    CPU-first merge of L30 and S30 index rasters.
    """

    def __init__(self, *, logger: Optional[Any] = None):
        self.logger = logger

    def merge_doy(self, *, cfg: MergeConfig, doy: int) -> Optional[str]:
        workdir = normalize_workdir(cfg.workdir)
        s30_files = self._get_files(doy=doy, workdir=workdir, year=cfg.year, frequency=cfg.frequency, overlap=cfg.overlap, index=cfg.index, sensor="S30")
        l30_files = self._get_files(doy=doy, workdir=workdir, year=cfg.year, frequency=cfg.frequency, overlap=cfg.overlap, index=cfg.index, sensor="L30")
        try:
            out = self._cpu_merge(
                s30_files=s30_files,
                l30_files=l30_files,
                workdir=workdir,
                year=int(cfg.year),
                frequency=int(cfg.frequency),
                overlap=bool(cfg.overlap),
                outdir=str(cfg.outdir),
                index=str(cfg.index),
                doy=int(doy),
            )
            return str(out) if out is not None else None
        except Exception as e:
            msg = str(e)
            if "Invalid dataset dimensions" in msg or "dimension" in msg.lower():
                if self.logger:
                    self.logger.warning(
                        f"merge skipping doy={doy} year={cfg.year} index={cfg.index}: {msg}. "
                        f"This usually means the mosaic/indices step produced empty or degenerate output "
                        f"(e.g. wrong year, no tiles overlap the AOI, or no HLS data for this period). "
                        f"S30 files: {len(s30_files)}, L30 files: {len(l30_files)}"
                    )
                return None
            raise

    def merge_year(self, *, cfg: MergeConfig) -> Dict[str, Any]:
        workdir = normalize_workdir(cfg.workdir)
        half_length = cfg.frequency // 2 if cfg.overlap else cfg.frequency
        doy_range = range(half_length, 365, half_length) if cfg.overlap else range(0, 365, cfg.frequency)

        written: List[str] = []
        skipped = 0
        for doy in doy_range:
            if doy >= 365:
                continue
            out = self.merge_doy(cfg=cfg, doy=int(doy))
            if out:
                written.append(out)
            else:
                skipped += 1
        return {
            "workdir": workdir,
            "year": cfg.year,
            "frequency": cfg.frequency,
            "overlap": cfg.overlap,
            "index": cfg.index,
            "written": len(written),
            "skipped": skipped,
            "outputs": written,
        }

    def _get_files(
        self,
        *,
        doy: int,
        workdir: str,
        year: int,
        frequency: int,
        overlap: bool,
        index: str,
        sensor: str,
    ) -> List[str]:
        from pathlib import Path

        filelist = sorted(Path(f"{workdir}/{sensor}/{year}").glob(f"*.{index}.tif"))
        pruned: List[str] = []
        for file in filelist:
            # HLS naming: HLS.<S30|L30>.<tile>.<YYYYDDD>....<band>.tif
            # Many scripts used split('.')[2] like "T50LKR.2025001" etc; keep robust:
            parts = str(file.name).split(".")
            if len(parts) < 4:
                continue
            # The date token we normalized in mosaics is usually the 4th part (index 3) as YYYYDDD
            # but some datasets place it elsewhere. Use first 7-digit token found.
            date_token = None
            for p in parts:
                if len(p) >= 7 and p[:7].isdigit():
                    date_token = p[:7]
                    break
            if not date_token:
                continue
            doy_file = int(date_token[4:7])

            if overlap and doy != 0:
                if (doy_file >= max(doy - frequency, 0)) and (doy_file < min(doy + frequency, 365)):
                    pruned.append(str(file))
            else:
                if doy_file >= doy and doy_file < doy + frequency:
                    pruned.append(str(file))
        return pruned

    def _cpu_merge(
        self,
        *,
        s30_files: List[str],
        l30_files: List[str],
        workdir: str,
        year: int,
        frequency: int,
        overlap: bool,
        outdir: str,
        index: str,
        doy: int,
    ) -> Optional["Path"]:
        # Port of the hardened CPU merge from the previous rs-mapper/merger.py
        import os
        from pathlib import Path

        import geopandas as gpd
        import numpy as np
        import rasterio
        import rasterio.warp
        from rasterio.enums import Resampling
        from rasterio.features import rasterize

        all_files = [*s30_files, *l30_files]
        if not all_files:
            if self.logger:
                self.logger.warning(
                    f"No input files found for merge: "
                    f"workdir={workdir}, year={year}, doy={doy}, index={index}. "
                    f"Expected to find *.{index}.tif in {workdir}/S30/{year} or {workdir}/L30/{year}. "
                    f"Check that Step 1 (download) completed successfully and Step 2 'mosaic' and 'indices' steps produced output."
                )
            return None

        ref_path = Path(all_files[0])
        if not ref_path.exists():
            raise RuntimeError(f"Reference raster not found: {ref_path}")

        # Validate that the reference raster is readable
        try:
            ref_size = ref_path.stat().st_size
        except Exception:
            ref_size = -1
        if ref_size <= 0:
            if self.logger:
                self.logger.warning(
                    f"merge: reference raster is empty/missing: {ref_path} ({ref_size} bytes), "
                    f"skipping doy={doy} year={year} index={index}"
                )
            return None

        vector_file = Path(workdir) / "boundaries" / "administrative" / "district.shp"
        if not vector_file.exists():
            fallback = Path("/app/data/boundaries/administrative/district.shp")
            vector_file = fallback if fallback.exists() else vector_file

        with rasterio.open(ref_path) as ref:
            ref_crs = ref.crs
            ref_transform = ref.transform
            height, width = ref.height, ref.width
            out_nodata = ref.nodata if ref.nodata is not None else -9999.0
            if self.logger:
                self.logger.debug(
                    f"merge ref: {ref_path.name} width={width} height={height} crs={ref_crs} "
                    f"transform={ref_transform} dtype={ref.dtypes}"
                )
            if int(width) <= 0 or int(height) <= 0:
                error_msg = (
                    f"Invalid reference raster dimensions: {ref_path} -> {width}x{height}. "
                    f"This usually means the mosaic or indices steps produced empty or corrupted output. "
                    f"Verify: (1) Step 1 downloaded HLS data, (2) HLS files are valid, "
                    f"(3) AOI overlaps with available HLS tiles, (4) Year {year} has data."
                )
                if self.logger:
                    self.logger.error(error_msg)
                raise RuntimeError(error_msg)

            if vector_file.exists() and ref_crs is not None:
                gdf = gpd.read_file(vector_file)
                if gdf.crs is None:
                    gdf = gdf.set_crs("EPSG:4326")
                gdf = gdf.to_crs(ref_crs)
                shapes = [(geom, 1) for geom in gdf.geometry if geom is not None and not geom.is_empty]
                mask = rasterize(shapes=shapes, out_shape=(height, width), transform=ref_transform, fill=0, dtype="uint8")
            else:
                mask = np.ones((height, width), dtype="uint8")

            # Canonical outputs live under: <workdir>/mosaic_imageries/<frequency>day/
            # (include year in filename to avoid collisions across years)
            if overlap:
                outpath = Path(workdir, outdir, f"overlap_{frequency * 2:d}day")
            else:
                outpath = Path(workdir, outdir, f"{frequency:d}day")
            outpath.mkdir(exist_ok=True, parents=True)
            outfile = Path(outpath, f"merged_{index}_{year}_doy{doy:03d}.tif")
            tmpfile = Path(str(outfile) + ".part")

            datasets = [rasterio.open(p) for p in all_files]
            try:
                profile = ref.profile.copy()
                use_tiling = not (width < 16 or height < 16)
                if use_tiling:
                    blockx = 256
                    blocky = 256
                    # Ensure multiples of 16
                    if blockx % 16 != 0:
                        blockx = ((blockx // 16) + 1) * 16
                    if blocky % 16 != 0:
                        blocky = ((blocky // 16) + 1) * 16
                    profile.update(tiled=True, blockxsize=blockx, blockysize=blocky)
                else:
                    profile.update(tiled=False)
                profile.update(count=1, nodata=float(out_nodata), compress="lzw")
                profile = sanitize_rasterio_profile_for_write(profile, context=f"merge {index} {year} doy{doy:03d}")

                if self.logger:
                    self.logger.debug(
                        f"merge write profile: doy={doy} index={index} "
                        f"w={profile.get('width')} h={profile.get('height')} "
                        f"tiled={profile.get('tiled')} bx={profile.get('blockxsize')} by={profile.get('blockysize')} "
                        f"crs={profile.get('crs')} driver={profile.get('driver')}"
                    )

                if tmpfile.exists():
                    try:
                        tmpfile.unlink()
                    except Exception:
                        pass

                with rasterio.open(tmpfile, "w", **profile) as dst:
                    for _, window in dst.block_windows(1):
                        out_arr = np.zeros((window.height, window.width), dtype="float32")
                        count_arr = np.zeros((window.height, window.width), dtype="float32")

                        for src in datasets:
                            src_arr = src.read(1, window=window, masked=False)
                            # Reproject/resample to ref grid if needed
                            if src.crs != ref_crs or src.transform != ref_transform or src_arr.shape != out_arr.shape:
                                tmp = np.full(out_arr.shape, float(out_nodata), dtype="float32")
                                rasterio.warp.reproject(
                                    source=src_arr,
                                    destination=tmp,
                                    src_transform=src.transform,
                                    src_crs=src.crs,
                                    dst_transform=ref_transform,
                                    dst_crs=ref_crs,
                                    resampling=Resampling.nearest,
                                    src_nodata=src.nodata,
                                    dst_nodata=float(out_nodata),
                                )
                                src_arr = tmp

                            valid = np.isfinite(src_arr)
                            if src.nodata is not None:
                                valid = valid & (src_arr != src.nodata)
                            out_arr[valid] += src_arr[valid].astype("float32")
                            count_arr[valid] += 1.0

                        # Average
                        with np.errstate(divide="ignore", invalid="ignore"):
                            out_arr = np.where(count_arr > 0, out_arr / count_arr, float(out_nodata))

                        # Apply mask
                        mwin = mask[window.row_off : window.row_off + window.height, window.col_off : window.col_off + window.width]
                        out_arr = np.where(mwin == 0, float(out_nodata), out_arr)

                        dst.write(out_arr.astype("float32"), 1, window=window)

                os.replace(tmpfile, outfile)
                return outfile
            finally:
                for ds in datasets:
                    try:
                        ds.close()
                    except Exception:
                        pass


