import os
import sys
from argparse import ArgumentParser
from pathlib import Path
from typing import List, Optional

import numpy as np


def _is_truthy(v: Optional[str]) -> bool:
    return str(v or "").strip().upper() in ("1", "YES", "TRUE", "ON")


def _cpu_count_valid(*, workdir: str, year: int, frequency: int, overlap: bool, index: str) -> None:
    """
    CPU fallback for environments where GeoStack/OpenCL is unavailable.

    Produces the same output artifacts as the GeoStack version:
    - valid_count_<INDEX>_<YEAR>.tif : float fraction [0..1] of valid observations
    - valid_values_<INDEX>_<YEAR>.tif : multi-band stack of per-DOY values
    """
    import rasterio
    from rasterio.features import rasterize
    import geopandas as gpd

    workdir = str(workdir or "/app/data")
    data_dir = Path(workdir) / "mosaic_optical" / "merged_L30_S30"
    if overlap:
        file_list = list((data_dir / "overlap" / f"{frequency}day" / f"{year}").glob(f"merged_{index}_doy*.tif"))
    else:
        file_list = list((data_dir / f"{frequency}day" / f"{year}").glob(f"merged_{index}_doy*.tif"))
    file_list = sorted(file_list, key=lambda s: int(str(s.name).split(".")[0].split("doy")[1]))
    if not file_list:
        raise RuntimeError(f"No merged rasters found to count. dir={data_dir} year={year} index={index}")

    vector_file = Path(workdir) / "boundaries" / "administrative" / "district.shp"
    if not vector_file.exists():
        fallback = Path("/app/data/boundaries/administrative/district.shp")
        if fallback.exists():
            vector_file = fallback

    with rasterio.open(file_list[0]) as ref:
        profile = ref.profile.copy()
        ref_crs = ref.crs
        transform = ref.transform
        height, width = ref.height, ref.width
        nodata = ref.nodata
        if nodata is None:
            nodata = -9999.0

    # Rasterize district polygons to mask (1 inside, 0 outside)
    if vector_file.exists() and ref_crs is not None:
        gdf = gpd.read_file(vector_file)
        if gdf.crs is None:
            gdf = gdf.set_crs("EPSG:4326")
        gdf = gdf.to_crs(ref_crs)
        shapes = [(geom, 1) for geom in gdf.geometry if geom is not None and not geom.is_empty]
        mask = rasterize(
            shapes=shapes,
            out_shape=(height, width),
            transform=transform,
            fill=0,
            dtype="uint8",
        )
    else:
        mask = np.ones((height, width), dtype="uint8")

    # valid_count
    count = np.zeros((height, width), dtype="float32")
    total = float(len(file_list))
    for p in file_list:
        with rasterio.open(p) as src:
            arr = src.read(1)
            valid = np.isfinite(arr)
            if src.nodata is not None:
                valid = valid & (arr != src.nodata)
            count[valid] += 1.0

    frac = count / total
    frac = frac.astype("float32")
    frac[mask == 0] = float(nodata)

    out_count = (data_dir / ("overlap" if overlap else "") / f"{frequency}day" / f"{year}").resolve()
    # For overlap layout, keep compatibility with existing path scheme
    if overlap:
        out_count = (data_dir / "overlap" / f"{frequency}day" / f"{year}").resolve()
    else:
        out_count = (data_dir / f"{frequency}day" / f"{year}").resolve()
    out_count.mkdir(parents=True, exist_ok=True)
    out_count_path = out_count / f"valid_count_{index}_{year}.tif"

    out_profile = profile.copy()
    out_profile.update(dtype="float32", count=1, nodata=float(nodata))
    with rasterio.open(out_count_path, "w", **out_profile) as dst:
        dst.write(frac, 1)

    # valid_values (multi-band stack)
    out_values_path = out_count / f"valid_values_{index}_{year}.tif"
    if not out_values_path.exists():
        out_profile2 = profile.copy()
        out_profile2.update(count=len(file_list), nodata=float(nodata))
        with rasterio.open(out_values_path, "w", **out_profile2) as dst:
            for i, p in enumerate(file_list, start=1):
                with rasterio.open(p) as src:
                    arr = src.read(1)
                    if src.nodata is None:
                        arr = arr.astype("float32")
                        arr[~np.isfinite(arr)] = float(nodata)
                    arr = arr.astype(out_profile2["dtype"], copy=False)
                    # apply district mask
                    arr = arr.copy()
                    arr[mask == 0] = float(nodata)
                    dst.write(arr, i)


def main():
    """Main function that can be called by orchestrator or run as script"""
    parser = ArgumentParser(description="script to count valid cell for a given year")
    parser.add_argument("--year", type=int, default=2024)
    parser.add_argument("--frequency", type=int, default=10)
    parser.add_argument('--overlap', action="store_true")
    parser.add_argument('--index', default='NDVI',
                        choices=['NDVI', 'NDWI', 'LSWI', 'mNDWI'])

    args = parser.parse_args()
    workdir = os.environ.get("workdir", "/app/data")

    enable_gpu = _is_truthy(os.environ.get("ENABLE_GPU"))
    if enable_gpu:
        # Keep GPU path only when explicitly enabled; otherwise default to CPU (avoids OpenCL init issues).
        try:
            # Lazy import so CPU runs never touch GeoStack/OpenCL.
            from geostack.raster import Raster
            from geostack.vector import Vector
            from geostack.runner import runScript
            from geostack.core import ProjectionParameters

            dataDir = f"{workdir}/mosaic_optical/merged_L30_S30"
            if args.overlap:
                fileList = list(Path(f"{dataDir}/overlap/{args.frequency}day/{args.year}").glob(
                    f"merged_{args.index}_doy*.tif"))
            else:
                fileList = list(Path(f"{dataDir}/{args.frequency}day/{args.year}").glob(
                    f"merged_{args.index}_doy*.tif"))
            fileList = sorted(fileList, key=lambda s: int(str(s.name).split(".")[0].split('doy')[1]))
            if not fileList:
                raise RuntimeError("No merged rasters found to count.")

            vectorFile = f"{workdir}/boundaries/administrative/district.shp"
            inpVec = Vector()
            inpVec.read(vectorFile)
            inpVec.setProjectionParameters(ProjectionParameters.from_epsg(4326))
            temp = inpVec.convert(ProjectionParameters.from_epsg(32750))

            outRaster = Raster(name='mask')
            outRaster.read(str(fileList[0]))
            rDim = outRaster.dimensions
            rasterised = temp.rasterise(abs(rDim.hx), script="output = 1;")
            rasterised.setProperty("name", "merged")

            baseRaster = Raster(name='base')
            baseRaster.read(str(fileList[0]))

            outpath = f"{dataDir}/{args.frequency}day/valid_count_{args.index}_{args.year}.tif"
            if args.overlap:
                outpath = f"{dataDir}/overlap/{args.frequency}day/valid_count_{args.index}_{args.year}.tif"

            if not Path(outpath).exists():
                output = Raster.init_with_raster('validCount', baseRaster)
                output.setAllCellValues(0.0)

                output.setVariableData("maxCount", len(fileList))
                script = "if (isValid_REAL(input)) { validCount += 1 / (validCount::maxCount) ;}"

                for rasterFile in fileList:
                    raster = Raster(name='input')
                    raster.read(str(rasterFile))
                    runScript(script, [output, raster])
                    del raster

                runScript("if (merged == 0 || isInvalid_REAL(merged)) {validCount = noData_REAL;}",
                          [output, rasterised])

                output.write(outpath)

            outpath = f"{dataDir}/{args.frequency}day/valid_values_{args.index}_{args.year}.tif"
            if args.overlap:
                outpath = f"{dataDir}/overlap/{args.frequency}day/valid_values_{args.index}_{args.year}.tif"
            if not Path(outpath).exists():
                output = Raster('validValues')
                dims = baseRaster.getRasterDimensions().to_dict()
                dims['dim'].update({"nz": len(fileList)})

                output.init(nx=dims['dim']["nx"], ny=dims['dim']["ny"], nz=dims['dim']["nz"],
                            hx=dims['dim']["hx"], hy=dims['dim']["hy"], hz=dims['dim']["hz"],
                            ox=dims['dim']["ox"], oy=dims['dim']["oy"], oz=dims['dim']["oz"],)
                output.setProjectionParameters(baseRaster.getProjectionParameters())

                script = "UINT loc = (UINT)input::index; validValues[loc] = input;"

                for i, rasterFile in enumerate(fileList):
                    raster = Raster(name='input')
                    raster.read(str(rasterFile))
                    raster.setVariableData("index", i)

                    dummy = Raster.init_with_raster('dummy', baseRaster)
                    runScript(script, [dummy, output, raster])
                    del raster
                output.write(outpath)
        except Exception:
            # Any OpenCL/GeoStack failure: fall back to CPU path.
            _cpu_count_valid(workdir=workdir, year=args.year, frequency=args.frequency, overlap=args.overlap, index=args.index)
    else:
        _cpu_count_valid(workdir=workdir, year=args.year, frequency=args.frequency, overlap=args.overlap, index=args.index)


if __name__ == "__main__":
    main()
