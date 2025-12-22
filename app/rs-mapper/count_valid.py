import os
import sys
import numpy as np
from pathlib import Path
from typing import List
from argparse import ArgumentParser

def configure_gdal_opencl():
    """
    Configure GDAL/GeoStack OpenCL based on GPU availability and environment settings.
    
    - If ENABLE_GPU=1 (or YES/TRUE), OpenCL is enabled (GPU acceleration)
    - If ENABLE_GPU=0 (or unset), OpenCL is disabled (safe default, prevents clGetPlatformIDs errors)
    - If CPL_OPENCL is explicitly set, that value is respected
    
    This must be called BEFORE importing GeoStack or GDAL libraries.
    """
    # Ensure OpenCV OpenCL is disabled (prevents "Cannot initialise OpenCL" errors)
    os.environ.setdefault("OPENCV_OPENCL_RUNTIME", "disabled")
    os.environ.setdefault("OPENCV_OPENCL_DEVICE", "disabled")
    
    # Check if explicitly set via CPL_OPENCL environment variable
    if "CPL_OPENCL" in os.environ and os.environ["CPL_OPENCL"].upper() != "NO":
        # User has explicitly enabled it (ENABLE_GPU=1), respect that
        return
    
    # Check ENABLE_GPU environment variable
    enable_gpu = os.environ.get("ENABLE_GPU", "0").upper() in ("1", "YES", "TRUE")
    
    if not enable_gpu:
        # GPU not enabled, disable OpenCL to prevent clGetPlatformIDs errors
        # Set multiple environment variables to ensure OpenCL is disabled
        os.environ["CPL_OPENCL"] = "NO"
        os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
        # Additional OpenCL disable flags for GeoStack/other libraries
        os.environ.setdefault("OPENCL_DEVICE", "OFF")
        os.environ.setdefault("OPENCL_DRIVER", "OFF")
    # else: OpenCL enabled, let GDAL use GPU acceleration

# Configure OpenCL BEFORE importing ANY GDAL or GeoStack libraries
# This is critical - OpenCL initialization happens at import time
configure_gdal_opencl()

# Optional override to use a local GeoStack source build instead of a pip/conda install.
# Example:
#   GEOSTACK_SRC=/path/to/geostack/py_build/python/src python count_valid.py ...
GEOSTACK_SRC = os.environ.get("GEOSTACK_SRC") or os.environ.get("GEOSTACK_PATH")
if GEOSTACK_SRC:
    sys.path.insert(0, GEOSTACK_SRC)

# Import GeoStack with OpenCL error handling
# Some GeoStack versions try to initialize OpenCL at import time
try:
    from geostack.raster import Raster
    from geostack.vector import Vector
    from geostack.runner import runScript
    from geostack.core import ProjectionParameters
except Exception as e:
    if "OpenCL" in str(e) or "opencl" in str(e).lower() or "clGetPlatformIDs" in str(e):
        # OpenCL initialization error - ensure it's disabled and retry
        os.environ["CPL_OPENCL"] = "NO"
        os.environ["OPENCL_DEVICE"] = "OFF"
        os.environ["OPENCL_DRIVER"] = "OFF"
        # Retry import
        from geostack.raster import Raster
        from geostack.vector import Vector
        from geostack.runner import runScript
        from geostack.core import ProjectionParameters
    else:
        raise


def main():
    """Main function that can be called by orchestrator or run as script"""
    parser = ArgumentParser(description="script to count valid cell for a given year")
    parser.add_argument("--year", type=int, default=2024)
    parser.add_argument("--frequency", type=int, default=10)
    parser.add_argument('--overlap', action="store_true")
    parser.add_argument('--index', default='NDVI',
                        choices=['NDVI', 'NDWI', 'LSWI', 'mNDWI'])

    args = parser.parse_args()
    workdir = os.environ.get('workdir', '/app/data')
    dataDir = f"{workdir}/mosaic_optical/merged_L30_S30"
    if args.overlap:
        fileList = list(Path(f"{dataDir}/overlap/{args.frequency}day/{args.year}").glob(
            f"merged_{args.index}_doy*.tif"))
    else:
        fileList = list(Path(f"{dataDir}/{args.frequency}day/{args.year}").glob(
            f"merged_{args.index}_doy*.tif"))
    filelist = sorted(fileList, key=lambda s: int(str(s.name).split(".")[0].split('doy')[1]))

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


if __name__ == "__main__":
    main()
