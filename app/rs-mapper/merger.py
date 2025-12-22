import os
import sys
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
#   GEOSTACK_SRC=/path/to/geostack/py_build/python/src python merger.py ...
GEOSTACK_SRC = os.environ.get("GEOSTACK_SRC") or os.environ.get("GEOSTACK_PATH")
if GEOSTACK_SRC:
    sys.path.insert(0, GEOSTACK_SRC)

# Import GeoStack with OpenCL error handling
# Some GeoStack versions try to initialize OpenCL at import time
try:
    from geostack.core import ProjectionParameters
    from geostack.raster import Raster, RasterFile
    from geostack.vector import Vector
    from geostack.runner import runScript, runVectorScript
except Exception as e:
    if "OpenCL" in str(e) or "opencl" in str(e).lower() or "clGetPlatformIDs" in str(e):
        # OpenCL initialization error - ensure it's disabled and retry
        os.environ["CPL_OPENCL"] = "NO"
        os.environ["OPENCL_DEVICE"] = "OFF"
        os.environ["OPENCL_DRIVER"] = "OFF"
        # Retry import
        from geostack.core import ProjectionParameters
        from geostack.raster import Raster, RasterFile
        from geostack.vector import Vector
        from geostack.runner import runScript, runVectorScript
    else:
        raise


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

    workdir = os.environ.get('workdir', '/app/data')

    vectorFile = f"/app/data/boundaries/administrative/district.shp"

    s30_files = get_sentinel_files(doy=args.doy,
                                   workdir=workdir,
                                   year=args.year,
                                   frequency=args.frequency,
                                   overlap=args.overlap,
                                   index=args.index)
    l30_files = get_landsat_files(doy=args.doy,
                                  workdir=workdir,
                                  year=args.year,
                                  frequency=args.frequency,
                                  overlap=args.overlap,
                                  index=args.index)

    inpVec = Vector()
    inpVec.read(vectorFile)
    inpVec.setProjectionParameters(ProjectionParameters.from_epsg(4326))
    temp = inpVec.convert(ProjectionParameters.from_epsg(32750))

    fileList = Path(f"{workdir}/L30/{args.year}").glob(f"*{args.index}.tif")

    outRaster = Raster(name='mask')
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
        doy_file = int(str(Path(file).name).split('.')[2][4:])
        name = f"d{doy_file}_s30"
        s30Fin[name] = Raster(name=name)
        s30Fin[name].read(file)

        script += f"value = {name}; if (isValid_REAL({name})) {{ merged += value; count += 1; }}\n"
        dataRaster.append(s30Fin[name])

    for file in l30_files:
        doy_file = int(str(Path(file).name).split('.')[2][4:])
        name = f"d{doy_file}_l30"
        l30Fin[name] = Raster(name=name)
        l30Fin[name].read(file)

        script += f"value = {name}; if (isValid_REAL({name})) {{ merged += value; count += 1; }}\n"
        dataRaster.append(l30Fin[name])

    script += "if (merged == 0) {merged = noData_REAL;} else { merged = merged / count; merged = (merged > -1.5 && merged < 2.5) ? merged : noData_REAL;}"

    if len(dataRaster) > 0:
        runScript(script, dataRaster)

        if args.overlap:
            outpath = Path(workdir, args.outdir, "overlap", f"{args.frequency * 2:d}day", f"{args.year:d}")
        else:
            outpath = Path(workdir, args.outdir, f"{args.frequency:d}day", f"{args.year:d}")
        outpath.mkdir(exist_ok=True, parents=True)
        outfile = Path(outpath, f"merged_{args.index}_doy{args.doy:03d}.tif")
        rasterised.write(str(outfile))


if __name__ == "__main__":
    main()
