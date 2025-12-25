import os
import sys
from argparse import ArgumentParser
from pathlib import Path
from typing import List, Optional


def _is_truthy(v: Optional[str]) -> bool:
    return str(v or "").strip().upper() in ("1", "YES", "TRUE", "ON")


def _normalize_workdir(workdir: str) -> str:
    """
    In container deployments, callers sometimes pass `workdir=data` (relative).
    Normalize to an absolute path so downstream path construction is stable.
    """
    w = (workdir or "").strip()
    if not w:
        return "/app/data"
    if w == "data":
        return "/app/data"
    if w.startswith("/"):
        return w
    # Relative: interpret as relative to /app (container WORKDIR)
    return str((Path("/app") / w).resolve())


def _cpu_merge(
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
) -> Optional[Path]:
    """
    CPU fallback for merging rasters when OpenCL is unavailable.

    GeoStack's `runScript()` is GPU/OpenCL-based, so it will fail on macOS/CPU-only
    Docker runs with "Cannot initialise OpenCL". This implementation reproduces the
    essential behavior using rasterio/geopandas.
    """
    import numpy as np
    import rasterio
    import rasterio.warp
    import rasterio.windows
    from rasterio.enums import Resampling
    from rasterio.features import rasterize
    # Window is unused; keep imports minimal
    import geopandas as gpd

    all_files = [*s30_files, *l30_files]
    if not all_files:
        # This is expected for early/empty DOY windows (e.g., doy=0) when the first
        # available granules start later in the year. Treat as a no-op.
        return None

    ref_path = Path(all_files[0])
    if not ref_path.exists():
        raise RuntimeError(f"Reference raster not found: {ref_path}")

    # Vector boundary (districts)
    vector_file = Path(workdir) / "boundaries" / "administrative" / "district.shp"
    if not vector_file.exists():
        # Backward-compatible fallback used in older scripts
        fallback = Path("/app/data/boundaries/administrative/district.shp")
        vector_file = fallback if fallback.exists() else vector_file

    with rasterio.open(ref_path) as ref:
        ref_crs = ref.crs
        ref_transform = ref.transform
        height, width = ref.height, ref.width
        out_nodata = ref.nodata
        if out_nodata is None:
            out_nodata = -9999.0

        # Rasterize district polygons to mask (1 inside, 0 outside)
        if vector_file.exists() and ref_crs is not None:
            gdf = gpd.read_file(vector_file)
            if gdf.crs is None:
                # Source data is generally EPSG:4326 in this project
                gdf = gdf.set_crs("EPSG:4326")
            gdf = gdf.to_crs(ref_crs)
            shapes = [(geom, 1) for geom in gdf.geometry if geom is not None and not geom.is_empty]
            mask = rasterize(
                shapes=shapes,
                out_shape=(height, width),
                transform=ref_transform,
                fill=0,
                dtype="uint8",
            )
        else:
            # If we can't build a mask, treat everything as in-bounds.
            mask = np.ones((height, width), dtype="uint8")

        # Output path
        if overlap:
            outpath = Path(workdir, outdir, "overlap", f"{frequency * 2:d}day", f"{year:d}")
        else:
            outpath = Path(workdir, outdir, f"{frequency:d}day", f"{year:d}")
        outpath.mkdir(exist_ok=True, parents=True)
        outfile = Path(outpath, f"merged_{index}_doy{doy:03d}.tif")
        tmpfile = Path(str(outfile) + ".part")

        # Open all datasets once
        datasets = [rasterio.open(p) for p in all_files]
        try:
            profile = ref.profile.copy()
            # NOTE: Some GTiff builds enforce that tile/block sizes are multiples of 16.
            # If we write tiled GeoTIFFs, ensure block sizes satisfy that constraint,
            # otherwise fall back to striped output.
            use_tiling = True
            if width < 16 or height < 16:
                use_tiling = False

            profile.update(
                driver="GTiff",
                count=1,
                dtype="float32",
                nodata=float(out_nodata),
                compress="LZW",
                BIGTIFF="IF_SAFER",
                tiled=use_tiling,
            )
            if use_tiling:
                bx = min(256, int(width))
                by = min(256, int(height))
                # Round down to nearest multiple of 16, but keep at least 16
                bx = max(16, (bx // 16) * 16)
                by = max(16, (by // 16) * 16)
                # If rounding caused blocks to exceed raster dims, fall back to striped output.
                if bx > width or by > height:
                    profile["tiled"] = False
                    profile.pop("blockxsize", None)
                    profile.pop("blockysize", None)
                else:
                    profile.update(blockxsize=bx, blockysize=by)

            # Always write atomically so a crash never leaves a corrupt .tif behind.
            if tmpfile.exists():
                try:
                    tmpfile.unlink()
                except Exception:
                    pass

            try:
                with rasterio.open(tmpfile, "w", **profile) as dst:
                    # Process in windows to avoid huge memory usage
                    for _, window in ref.block_windows(1):
                        win_h, win_w = int(window.height), int(window.width)
                        sum_arr = np.zeros((win_h, win_w), dtype="float32")
                        cnt_arr = np.zeros((win_h, win_w), dtype="uint16")

                        # Slice mask for window
                        r0 = int(window.row_off)
                        c0 = int(window.col_off)
                        mask_win = mask[r0 : r0 + win_h, c0 : c0 + win_w]

                        # Window transform for the destination grid
                        dst_win_transform = rasterio.windows.transform(window, ref_transform)

                        for ds in datasets:
                            # Fast path: aligned datasets can be window-read directly.
                            try:
                                arr = ds.read(
                                    1,
                                    window=window,
                                    masked=True,
                                    boundless=True,
                                    fill_value=float(ds.nodata) if ds.nodata is not None else float(out_nodata),
                                ).astype("float32")

                                # Some sources return unexpected shapes; fall back to reprojection.
                                if arr.shape != (win_h, win_w):
                                    raise ValueError("shape mismatch")
                                if ds.crs != ref_crs or ds.transform != ref_transform or ds.width != width or ds.height != height:
                                    raise ValueError("grid mismatch")
                            except Exception:
                                data = np.full((win_h, win_w), float(out_nodata), dtype="float32")
                                rasterio.warp.reproject(
                                    source=rasterio.band(ds, 1),
                                    destination=data,
                                    src_transform=ds.transform,
                                    src_crs=ds.crs,
                                    dst_transform=dst_win_transform,
                                    dst_crs=ref_crs,
                                    src_nodata=float(ds.nodata) if ds.nodata is not None else None,
                                    dst_nodata=float(out_nodata),
                                    resampling=Resampling.nearest,
                                )
                                arr = np.ma.masked_where(data == float(out_nodata), data)

                            valid = (~arr.mask) & np.isfinite(arr.data) & (mask_win == 1)
                            if valid.any():
                                sum_arr[valid] += arr.data[valid]
                                cnt_arr[valid] += 1

                        out = np.full((win_h, win_w), float(out_nodata), dtype="float32")
                        has = cnt_arr > 0
                        out[has] = sum_arr[has] / cnt_arr[has].astype("float32")

                        # Clamp to expected range, else nodata
                        in_range = has & (out > -1.5) & (out < 2.5)
                        out[has & ~in_range] = float(out_nodata)

                        # Ensure outside mask is nodata
                        out[mask_win != 1] = float(out_nodata)

                        dst.write(out, 1, window=window)

                # Atomic replace
                os.replace(tmpfile, outfile)
                return outfile
            finally:
                # Best-effort cleanup
                if tmpfile.exists():
                    try:
                        tmpfile.unlink()
                    except Exception:
                        pass
        finally:
            for ds in datasets:
                try:
                    ds.close()
                except Exception:
                    pass


def _gpu_merge_geostack(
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
) -> Path:
    """
    Original GeoStack GPU/OpenCL merge path.
    Only call this when OpenCL is available (ENABLE_GPU=1).
    """

    from geostack.core import ProjectionParameters
    from geostack.raster import Raster
    from geostack.vector import Vector
    from geostack.runner import runScript

    vector_file = f"{workdir}/boundaries/administrative/district.shp"
    inpVec = Vector()
    inpVec.read(vector_file)
    inpVec.setProjectionParameters(ProjectionParameters.from_epsg(4326))
    temp = inpVec.convert(ProjectionParameters.from_epsg(32750))

    # Use first L30 as reference (matches historical behavior)
    fileList = Path(f"{workdir}/L30/{year}").glob(f"*{index}.tif")
    outRaster = Raster(name="mask")
    outRaster.read(str(next(fileList)))
    rDim = outRaster.dimensions
    rasterised = temp.rasterise(abs(rDim.hx), script="output = 1;")
    rasterised.setProperty("name", "merged")

    s30Fin = {}
    l30Fin = {}
    dataRaster = []
    if len(s30_files) > 0 or len(l30_files) > 0:
        dataRaster.append(rasterised)

    script = "merged = 0; UINT count = 0; REAL value = 0;"
    for file in s30_files:
        doy_file = int(str(Path(file).name).split(".")[2][4:])
        name = f"d{doy_file}_s30"
        s30Fin[name] = Raster(name=name)
        s30Fin[name].read(file)

        script += f"value = {name}; if (isValid_REAL({name})) {{ merged += value; count += 1; }}\n"
        dataRaster.append(s30Fin[name])

    for file in l30_files:
        doy_file = int(str(Path(file).name).split(".")[2][4:])
        name = f"d{doy_file}_l30"
        l30Fin[name] = Raster(name=name)
        l30Fin[name].read(file)

        script += f"value = {name}; if (isValid_REAL({name})) {{ merged += value; count += 1; }}\n"
        dataRaster.append(l30Fin[name])

    # NOTE: original used merged==0 as a proxy for nodata; keep behavior, but count is safer.
    script += "if (count == 0) {merged = noData_REAL;} else { merged = merged / count; merged = (merged > -1.5 && merged < 2.5) ? merged : noData_REAL;}"

    if len(dataRaster) > 0:
        runScript(script, dataRaster)

        if overlap:
            outpath = Path(workdir, outdir, "overlap", f"{frequency * 2:d}day", f"{year:d}")
        else:
            outpath = Path(workdir, outdir, f"{frequency:d}day", f"{year:d}")
        outpath.mkdir(exist_ok=True, parents=True)
        outfile = Path(outpath, f"merged_{index}_doy{doy:03d}.tif")
        rasterised.write(str(outfile))
        return outfile

    raise RuntimeError("No rasters were provided to GPU merge")


def get_landsat_files(doy: int = 30,
                      workdir: str = '/app',
                      year: int = 2024,
                      frequency: int = 10,
                      overlap: bool = False,
                      index: str = "NDVI",
                      sensor: str = "L30") -> List[str]:
    filelist = sorted(Path(f"{workdir}/{sensor}/{year}").glob(f"*.{index}.tif"))
    pruned = []
    for file in filelist:
        doy_file = int(str(file.name).split('.')[2][4:])
        if overlap and doy != 0:
            if (doy_file >= max(doy - frequency, 0) and 
                doy_file < min(doy + frequency, 365)):
                pruned.append(str(file))
        else:
            if doy_file >= doy and doy_file < doy + frequency:
                pruned.append(str(file))
    return pruned


def get_sentinel_files(doy: int = 30,
                       workdir: str = '/app',
                       year: int = 2024,
                       frequency: int = 10,
                       overlap: bool = False,
                       index: str = "NDVI",
                       sensor: str = "S30") -> List[str]:
    filelist = sorted(Path(f"{workdir}/{sensor}/{year}").glob(f"*.{index}.tif"))
    pruned = []
    for file in filelist:
        doy_file = int(str(file.name).split('.')[2][4:])
        if overlap and doy != 0:
            if (doy_file >= max(doy - frequency, 0) and 
                doy_file < min(doy + frequency, 365)):
                pruned.append(str(file))
        else:
            if doy_file >= doy and doy_file < doy + frequency:
                pruned.append(str(file))
    return pruned


def main():
    """Main function that can be called by orchestrator or run as script"""
    parser = ArgumentParser(description="script to merge raster")
    parser.add_argument('--doy', type=int, default=30)
    parser.add_argument('--year', type=int, default=2024)
    parser.add_argument('--frequency', type=int, default=10)
    parser.add_argument('--overlap', action="store_true")
    parser.add_argument('--outdir', type=str,
                        default='mosaic_optical/merged_L30_S30')
    parser.add_argument('--index', default='NDVI',
                        choices=['NDVI', 'NDWI', 'LSWI', 'mNDWI'])
    args = parser.parse_args()

    workdir = _normalize_workdir(os.environ.get("workdir", "/app/data"))

    s30_files = get_sentinel_files(
        doy=args.doy,
        workdir=workdir,
        year=args.year,
        frequency=args.frequency,
        overlap=args.overlap,
        index=args.index,
    )
    l30_files = get_landsat_files(
        doy=args.doy,
        workdir=workdir,
        year=args.year,
        frequency=args.frequency,
        overlap=args.overlap,
        index=args.index,
    )

    enable_gpu = _is_truthy(os.environ.get("ENABLE_GPU"))
    if not s30_files and not l30_files:
        # No data for this DOY window; skip quietly so orchestrator can continue.
        print(
            f"[merger.py] Skip: no input rasters for window "
            f"(workdir={workdir} year={args.year} index={args.index} doy={args.doy} overlap={args.overlap} frequency={args.frequency})"
        )
        return
    if not enable_gpu:
        # CPU-safe default for macOS/CPU-only Docker
        outfile = _cpu_merge(
            s30_files=s30_files,
            l30_files=l30_files,
            workdir=workdir,
            year=args.year,
            frequency=args.frequency,
            overlap=args.overlap,
            outdir=args.outdir,
            index=args.index,
            doy=args.doy,
        )
        if outfile is None:
            print(
                f"[merger.py] Skip: no input rasters for window "
                f"(workdir={workdir} year={args.year} index={args.index} doy={args.doy} overlap={args.overlap} frequency={args.frequency})"
            )
            return
        print(f"[merger.py] CPU merge complete: {outfile}")
        return

    # GPU/OpenCL path (ENABLE_GPU=1)
    outfile = _gpu_merge_geostack(
        s30_files=s30_files,
        l30_files=l30_files,
        workdir=workdir,
        year=args.year,
        frequency=args.frequency,
        overlap=args.overlap,
        outdir=args.outdir,
        index=args.index,
        doy=args.doy,
    )
    print(f"[merger.py] GPU merge complete: {outfile}")


if __name__ == "__main__":
    main()
