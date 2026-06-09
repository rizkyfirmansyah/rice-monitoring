from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any, Dict, List, Optional

from .utils import normalize_aoi_names, normalize_workdir, sanitize_rasterio_profile_for_write


def merged_index_raster_dir(
    *,
    workdir: str,
    year: int,
    frequency: int,
    overlap: bool,
    outdir: str = "mosaic_imageries",
) -> Path:
    """Reference layout for merged rasters: <outdir>/<frequency>day/<year>/."""
    root = Path(normalize_workdir(workdir)) / outdir
    if overlap:
        return root / "overlap" / f"{int(frequency) * 2}day" / f"{int(year)}"
    return root / f"{int(frequency)}day" / f"{int(year)}"


def legacy_merged_index_raster_dir(
    *,
    workdir: str,
    frequency: int,
    overlap: bool,
    outdir: str = "mosaic_imageries",
) -> Path:
    """Backward-compatible legacy layout used before reference parity change."""
    root = Path(normalize_workdir(workdir)) / outdir
    if overlap:
        return root / f"overlap_{int(frequency) * 2}day"
    return root / f"{int(frequency)}day"


def valid_values_output_dir(
    *,
    workdir: str,
    frequency: int,
    overlap: bool,
    outdir: str = "mosaic_imageries",
) -> Path:
    """
    Directory for valid_count/valid_values outputs.
    Matches reference count_valid.py outputs under <outdir>/<frequency>day/.
    """
    root = Path(normalize_workdir(workdir)) / outdir
    if overlap:
        return root / "overlap" / f"{int(frequency) * 2}day"
    return root / f"{int(frequency)}day"


def list_merged_index_rasters(
    *,
    workdir: str,
    year: int,
    frequency: int,
    overlap: bool,
    index: str,
    outdir: str = "mosaic_imageries",
) -> List[Path]:
    """List merged rasters produced by MergeService.merge_year (same role as wri-rs-mapper merger.py)."""
    in_dir_ref = merged_index_raster_dir(
        workdir=workdir,
        year=year,
        frequency=frequency,
        overlap=overlap,
        outdir=outdir,
    )
    in_dir_legacy = legacy_merged_index_raster_dir(
        workdir=workdir,
        frequency=frequency,
        overlap=overlap,
        outdir=outdir,
    )
    idx = str(index).strip()
    # Keep only canonical median window files: merged_<INDEX>_<YEAR>_doyNNN.tif
    files_ref = list(in_dir_ref.glob(f"merged_{idx}_{int(year)}_doy[0-9][0-9][0-9].tif"))
    files_legacy = list(in_dir_legacy.glob(f"merged_{idx}_{int(year)}_doy[0-9][0-9][0-9].tif"))
    # Prefer reference layout order; append legacy-only files for backward compatibility.
    files = [*files_ref, *[p for p in files_legacy if p not in set(files_ref)]]

    def _doy_key(p: Path) -> int:
        stem = p.stem
        m = re.search(r"doy(\d{3})$", stem)
        if not m:
            return 0
        return int(m.group(1))

    return sorted(files, key=_doy_key)


def require_merged_index_rasters(
    *,
    workdir: str,
    year: int,
    frequency: int,
    overlap: bool,
    index: str,
    outdir: str = "mosaic_imageries",
    min_count: int = 1,
) -> List[Path]:
    """
    Fail fast before count_valid with an actionable error if merge outputs are missing.

    Reference parity: wri-rs-mapper merger.py writes merged stacks; count_valid consumes them.
    In-repo equivalent: MergeService.merge_year (RSPreprocessor / orchestrator Step 2 'merge').
    """
    paths = list_merged_index_rasters(
        workdir=workdir,
        year=year,
        frequency=frequency,
        overlap=overlap,
        index=index,
        outdir=outdir,
    )
    if len(paths) < int(min_count):
        in_dir_ref = merged_index_raster_dir(
            workdir=workdir,
            year=year,
            frequency=frequency,
            overlap=overlap,
            outdir=outdir,
        )
        in_dir_legacy = legacy_merged_index_raster_dir(
            workdir=workdir,
            frequency=frequency,
            overlap=overlap,
            outdir=outdir,
        )
        raise FileNotFoundError(
            f"Need merged index rasters before count_valid: expected at least {min_count} file(s) matching "
            f"merged_{index}_{year}_doy*.tif under {in_dir_ref} (reference layout) or {in_dir_legacy} "
            f"(legacy layout), found {len(paths)}. "
            "Produce them with RSPreprocessor (steps including 'merge'), orchestrator Step 2, "
            "or RiceInferenceService step 'merge_year' / in-process MergeService.merge_year — "
            "see app/services/rs_mapper_lib/merge.py (port of reference merger.py)."
        )
    return paths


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
    aoi_names: Optional[List[str]] = None
    district_field: str = "district"


def _parse_hls_yyyyddd_from_name(filename: str) -> Optional[Tuple[int, int]]:
    """
    Parse (calendar_year, doy) from an HLS-style filename token YYYYDDD or YYYYDDDT....
    Returns None when no valid token is found.
    """
    for part in str(filename).split("."):
        if len(part) < 7 or not part[:7].isdigit():
            continue
        token = part[:7]
        year = int(token[:4])
        doy = int(token[4:7])
        if 1 <= doy <= 366:
            return year, doy
    return None


class MergeService:
    """
    CPU-first merge of L30 and S30 index rasters.
    """

    def __init__(self, *, logger: Optional[Any] = None):
        self.logger = logger

    def _scan_available_doys(
        self,
        *,
        workdir: str,
        year: int,
        index: str,
    ) -> List[int]:
        """Unique DOYs present in S30/L30 index rasters for the given calendar year."""
        doys: set[int] = set()
        for sensor in ("S30", "L30"):
            for fp in Path(f"{workdir}/{sensor}/{int(year)}").glob(f"*.{index}.tif"):
                parsed = _parse_hls_yyyyddd_from_name(fp.name)
                if parsed is None:
                    continue
                y, d = parsed
                if y == int(year):
                    doys.add(int(d))
        return sorted(doys)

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
                aoi_names=normalize_aoi_names(cfg.aoi_names) or [],
                district_field=str(cfg.district_field or "district"),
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

        available_doys = self._scan_available_doys(
            workdir=workdir,
            year=int(cfg.year),
            index=str(cfg.index),
        )
        if self.logger:
            if available_doys:
                self.logger.info(
                    f"[rs_mapper_lib] merge index inventory year={int(cfg.year)} index={str(cfg.index)}: "
                    f"{len(available_doys)} scene DOY(s) in {workdir}/S30|L30/{int(cfg.year)} "
                    f"(DOY {available_doys[0]:03d}–{available_doys[-1]:03d}). "
                    f"Empty composite windows later in the year are normal when Step 1 only covered part of the season."
                )
            else:
                self.logger.warning(
                    f"[rs_mapper_lib] merge found no *.{str(cfg.index)}.tif inputs under "
                    f"{workdir}/S30/{int(cfg.year)} or {workdir}/L30/{int(cfg.year)}. "
                    "Run mosaic + indices first, or check year/workdir."
                )

        written: List[str] = []
        skipped = 0
        empty_windows = 0
        for doy in doy_range:
            if doy >= 365:
                continue
            s30_files = self._get_files(
                doy=int(doy),
                workdir=workdir,
                year=int(cfg.year),
                frequency=int(cfg.frequency),
                overlap=bool(cfg.overlap),
                index=str(cfg.index),
                sensor="S30",
            )
            l30_files = self._get_files(
                doy=int(doy),
                workdir=workdir,
                year=int(cfg.year),
                frequency=int(cfg.frequency),
                overlap=bool(cfg.overlap),
                index=str(cfg.index),
                sensor="L30",
            )
            if not s30_files and not l30_files:
                empty_windows += 1
                if self.logger:
                    self.logger.debug(
                        f"[rs_mapper_lib] merge skip empty window year={int(cfg.year)} index={str(cfg.index)} "
                        f"doy={int(doy):03d} (no scenes in this {int(cfg.frequency)}-day composite)"
                    )
                skipped += 1
                continue
            if self.logger:
                self.logger.info(
                    f"[rs_mapper_lib] merge input counts year={int(cfg.year)} index={str(cfg.index)} "
                    f"doy={int(doy):03d} S30={len(s30_files)} L30={len(l30_files)}"
                )
            out = self.merge_doy(cfg=cfg, doy=int(doy))
            if out:
                written.append(out)
            else:
                skipped += 1
        if self.logger and available_doys and not written:
            self.logger.warning(
                f"[rs_mapper_lib] merge produced no outputs for year={int(cfg.year)} index={str(cfg.index)} "
                f"despite {len(available_doys)} input scene DOY(s). "
                "Check AOI mask overlap, raster validity, or district shapefile/aoi_names."
            )
        elif self.logger and written:
            self.logger.info(
                f"[rs_mapper_lib] merge complete year={int(cfg.year)} index={str(cfg.index)}: "
                f"written={len(written)} skipped_windows={skipped} (empty={empty_windows})"
            )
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
            parsed = _parse_hls_yyyyddd_from_name(file.name)
            if parsed is None:
                continue
            year_file, doy_file = parsed
            if int(year_file) != int(year):
                continue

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
        aoi_names: Optional[List[str]],
        district_field: str,
    ) -> Optional["Path"]:
        # Port of the hardened CPU merge from the previous rs-mapper/merger.py
        import os
        import warnings
        from pathlib import Path

        import geopandas as gpd
        import numpy as np
        import rasterio
        import rasterio.warp
        from rasterio.enums import Resampling
        from rasterio.features import rasterize
        from rasterio.windows import transform as window_transform

        all_files = [*s30_files, *l30_files]
        if not all_files:
            # merge_year skips empty windows before calling merge_doy; keep this as debug guard.
            if self.logger:
                self.logger.debug(
                    f"merge_doy called with no inputs: workdir={workdir}, year={year}, "
                    f"doy={doy}, index={index}"
                )
            return None

        # Filter to readable, non-degenerate rasters and select a stable reference grid.
        valid_files: List[str] = []
        ref_scores: Dict[str, float] = {}
        for p in all_files:
            pp = Path(str(p))
            if not pp.exists():
                continue
            try:
                if pp.stat().st_size <= 0:
                    continue
                with rasterio.open(pp) as ds_chk:
                    if int(ds_chk.width) <= 0 or int(ds_chk.height) <= 0:
                        continue
                    # Score candidate reference by finite coverage (quick subsample).
                    h_s = max(1, min(512, int(ds_chk.height)))
                    w_s = max(1, min(512, int(ds_chk.width)))
                    arr_s = ds_chk.read(1, out_shape=(h_s, w_s), masked=False)
                    v_s = np.isfinite(arr_s)
                    if ds_chk.nodata is not None:
                        v_s = v_s & (arr_s != ds_chk.nodata)
                    ref_scores[str(pp)] = float(np.mean(v_s)) if arr_s.size else 0.0
                valid_files.append(str(pp))
            except Exception:
                continue
        if not valid_files:
            if self.logger:
                self.logger.warning(
                    f"merge: no valid rasters after filtering for doy={doy} year={year} index={index}. "
                    f"candidates={len(all_files)}"
                )
            return None
        # Choose reference with highest finite coverage; fall back to first.
        ref_path = Path(max(valid_files, key=lambda x: ref_scores.get(str(x), 0.0)))
        if self.logger:
            self.logger.info(
                f"[rs_mapper_lib] merge selected reference: doy={doy:03d} index={index} "
                f"ref={ref_path.name} finite_score~{ref_scores.get(str(ref_path), 0.0):.4f} "
                f"candidates={len(valid_files)}"
            )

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
                if self.logger:
                    self.logger.warning(
                        f"merge: reference raster degenerate after filtering ({width}x{height}) "
                        f"doy={doy} year={year} index={index} ref={ref_path}"
                    )
                return None

            if vector_file.exists() and ref_crs is not None:
                gdf = gpd.read_file(vector_file)
                if gdf.crs is None:
                    gdf = gdf.set_crs("EPSG:4326")
                gdf = gdf.to_crs(ref_crs)
                aoi_norm = normalize_aoi_names(aoi_names) or []
                if aoi_norm and str(district_field) in gdf.columns:
                    wanted = {" ".join(str(x).strip().lower().split()) for x in aoi_norm if str(x).strip()}
                    if wanted:
                        gdf_f = gdf[
                            gdf[str(district_field)]
                            .astype(str)
                            .map(lambda v: " ".join(str(v).strip().lower().split()))
                            .isin(wanted)
                        ]
                        if gdf_f.empty:
                            raise RuntimeError(
                                f"AOI filter matched zero districts in merge: aoi_names={aoi_norm}, "
                                f"district_field={district_field!r}, shapefile={vector_file}. "
                                "Check AOI names exactly match district attributes."
                            )
                        gdf = gdf_f
                shapes = [(geom, 1) for geom in gdf.geometry if geom is not None and not geom.is_empty]
                if not shapes:
                    raise RuntimeError(
                        f"Merge AOI mask is empty (no valid geometries): shapefile={vector_file}, "
                        f"aoi_names={aoi_norm if 'aoi_norm' in locals() else []}"
                    )
                mask = rasterize(shapes=shapes, out_shape=(height, width), transform=ref_transform, fill=0, dtype="uint8")
                if not bool(mask.any()):
                    if self.logger:
                        self.logger.error(
                            "Merge AOI mask has zero overlap with raster grid; falling back to full-scene mask "
                            f"for this window. shapefile={vector_file}, "
                            f"aoi_names={aoi_norm if 'aoi_norm' in locals() else []}, "
                            f"ref_crs={ref_crs}, ref_shape=({height},{width}). "
                            "Check CRS/extents and AOI selection."
                        )
                    mask = np.ones((height, width), dtype="uint8")
            else:
                mask = np.ones((height, width), dtype="uint8")

            # Reference-compatible merge layout:
            #   <workdir>/<outdir>/<frequency>day/<year>/merged_<INDEX>_<year>_doyXXX.tif
            # Keep filename with year for compatibility with existing consumers.
            if overlap:
                outpath = Path(workdir, outdir, "overlap", f"{frequency * 2:d}day", f"{year:d}")
            else:
                outpath = Path(workdir, outdir, f"{frequency:d}day", f"{year:d}")
            outpath.mkdir(exist_ok=True, parents=True)
            outfile = Path(outpath, f"merged_{index}_{year}_doy{doy:03d}.tif")
            # Additional deterministic per-window outputs:
            # - min/max across valid co-incident observations
            # - amplitude = max - min
            outfile_min = Path(outpath, f"merged_{index}_{year}_doy{doy:03d}_min.tif")
            outfile_max = Path(outpath, f"merged_{index}_{year}_doy{doy:03d}_max.tif")
            outfile_amp = Path(outpath, f"merged_{index}_{year}_doy{doy:03d}_amp.tif")
            tmpfile = Path(str(outfile) + ".part")
            tmpfile_min = Path(str(outfile_min) + ".part")
            tmpfile_max = Path(str(outfile_max) + ".part")
            tmpfile_amp = Path(str(outfile_amp) + ".part")

            datasets = [rasterio.open(p) for p in valid_files]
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

                with rasterio.open(tmpfile, "w", **profile) as dst_med, rasterio.open(tmpfile_min, "w", **profile) as dst_min, rasterio.open(tmpfile_max, "w", **profile) as dst_max, rasterio.open(tmpfile_amp, "w", **profile) as dst_amp:
                    for _, window in dst_med.block_windows(1):
                        vals: List[np.ndarray] = []

                        for src in datasets:
                            # Read/reproject directly into this destination window.
                            # Important: when source grids differ, reading src with the destination
                            # window indices is incorrect and can create empty slices.
                            if src.crs != ref_crs or src.transform != ref_transform:
                                src_arr = np.full((window.height, window.width), float(out_nodata), dtype="float32")
                                rasterio.warp.reproject(
                                    source=rasterio.band(src, 1),
                                    destination=src_arr,
                                    src_transform=src.transform,
                                    src_crs=src.crs,
                                    dst_transform=window_transform(window, ref_transform),
                                    dst_crs=ref_crs,
                                    resampling=Resampling.nearest,
                                    src_nodata=src.nodata,
                                    dst_nodata=float(out_nodata),
                                )
                            else:
                                src_arr = src.read(
                                    1,
                                    window=window,
                                    boundless=True,
                                    fill_value=float(out_nodata),
                                    masked=False,
                                )

                            valid = np.isfinite(src_arr)
                            if src.nodata is not None:
                                valid = valid & (src_arr != src.nodata)
                            layer = np.full(src_arr.shape, np.nan, dtype="float32")
                            layer[valid] = src_arr[valid].astype("float32")
                            vals.append(layer)

                        # Pixel-wise temporal composite inside this DOY window:
                        # use median over valid co-incident observations.
                        if vals:
                            stack = np.stack(vals, axis=0)
                            with warnings.catch_warnings():
                                warnings.simplefilter("ignore", category=RuntimeWarning)
                                out_med = np.nanmedian(stack, axis=0).astype("float32")
                                out_min = np.nanmin(stack, axis=0).astype("float32")
                                out_max = np.nanmax(stack, axis=0).astype("float32")
                        else:
                            out_med = np.full((window.height, window.width), float(out_nodata), dtype="float32")
                            out_min = np.full((window.height, window.width), float(out_nodata), dtype="float32")
                            out_max = np.full((window.height, window.width), float(out_nodata), dtype="float32")
                        out_amp = (out_max - out_min).astype("float32")

                        valid_any = np.isfinite(out_med)
                        out_med = np.where(valid_any, out_med, float(out_nodata))
                        out_min = np.where(np.isfinite(out_min), out_min, float(out_nodata))
                        out_max = np.where(np.isfinite(out_max), out_max, float(out_nodata))
                        out_amp = np.where(np.isfinite(out_amp) & valid_any, out_amp, float(out_nodata))

                        # Reference merger.py: drop values outside (-1.5, 2.5) for spectral indices
                        idx_u = str(index).upper()
                        if idx_u in ("NDVI", "LSWI", "NDWI", "MNDWI"):
                            in_range_med = (out_med > -1.5) & (out_med < 2.5)
                            in_range_min = (out_min > -1.5) & (out_min < 2.5)
                            in_range_max = (out_max > -1.5) & (out_max < 2.5)
                            out_med = np.where(valid_any & in_range_med, out_med, float(out_nodata))
                            out_min = np.where(valid_any & in_range_min, out_min, float(out_nodata))
                            out_max = np.where(valid_any & in_range_max, out_max, float(out_nodata))
                            # amplitude is derived; keep only where we had any valid obs
                            out_amp = np.where(valid_any, out_amp, float(out_nodata))

                        # Apply mask
                        mwin = mask[window.row_off : window.row_off + window.height, window.col_off : window.col_off + window.width]
                        out_med = np.where(mwin == 0, float(out_nodata), out_med)
                        out_min = np.where(mwin == 0, float(out_nodata), out_min)
                        out_max = np.where(mwin == 0, float(out_nodata), out_max)
                        out_amp = np.where(mwin == 0, float(out_nodata), out_amp)

                        dst_med.write(out_med.astype("float32"), 1, window=window)
                        dst_min.write(out_min.astype("float32"), 1, window=window)
                        dst_max.write(out_max.astype("float32"), 1, window=window)
                        dst_amp.write(out_amp.astype("float32"), 1, window=window)

                os.replace(tmpfile, outfile)
                os.replace(tmpfile_min, outfile_min)
                os.replace(tmpfile_max, outfile_max)
                os.replace(tmpfile_amp, outfile_amp)
                return outfile
            except Exception:
                # Keep output directory clean on failed/interrupted writes.
                for t in (tmpfile, tmpfile_min, tmpfile_max, tmpfile_amp):
                    try:
                        if t.exists():
                            t.unlink()
                    except Exception:
                        pass
                raise
            finally:
                for ds in datasets:
                    try:
                        ds.close()
                    except Exception:
                        pass


