from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np

from .utils import is_truthy, normalize_workdir
from .utils import sanitize_rasterio_profile_for_write
from app.services import config_store
import logging

@dataclass(frozen=True)
class CountValidConfig:
    workdir: str = "/app/data"
    year: int = 2024
    frequency: int = 30
    overlap: bool = False
    index: str = "NDVI"


class CountValidService:
    """
    CPU-first implementation of valid_count/valid_values generation.
    Uses GeoStack only when ENABLE_GPU=1 (lazy import).
    """

    def __init__(self, *, logger: Optional[Any] = None):
        self.logger = logger

    def run(self, *, cfg: CountValidConfig) -> Dict[str, Any]:
        workdir = normalize_workdir(cfg.workdir)
        enable_gpu = config_store.get_bool("ENABLE_GPU", False)
        if enable_gpu:
            try:
                return self._gpu_run(workdir=workdir, cfg=cfg)
            except Exception as e:
                if self.logger:
                    self.logger.warning(f"count_valid GPU failed; falling back to CPU: {e}")
        return self._cpu_run(workdir=workdir, cfg=cfg)

    def _cpu_run(self, *, workdir: str, cfg: CountValidConfig) -> Dict[str, Any]:
        import rasterio
        from rasterio.features import rasterize
        import geopandas as gpd

        # modification over the original code: https://github.com/csiro/wri-rs-mapper/blob/main/count_valid.py#L32 with default running in CPU mode
        # Read merged rasters from canonical location:
        # <workdir>/mosaic_imageries/<frequency>day/merged_<INDEX>_<YEAR>_doy*.tif
        data_dir = Path(workdir) / "mosaic_imageries"
        if cfg.overlap:
            in_dir = data_dir / f"overlap_{cfg.frequency * 2}day"
        else:
            in_dir = data_dir / f"{cfg.frequency}day"
        file_list = list(in_dir.glob(f"merged_{cfg.index}_{cfg.year}_doy*.tif"))
        file_list = sorted(file_list, key=lambda s: int(str(s.name).split(".")[0].split("doy")[1]))
        logging.info(f"CPU mode enabled for count_valid; found {len(file_list)} files to process in {in_dir}")
        if not file_list:
            raise RuntimeError(f"No merged rasters found to count. dir={in_dir} year={cfg.year} index={cfg.index}")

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
            if int(width) <= 0 or int(height) <= 0:
                raise RuntimeError(f"Invalid reference raster dimensions: {file_list[0]} -> {width}x{height}")

        # Rasterize district polygons to mask (1 inside, 0 outside)
        if vector_file.exists() and ref_crs is not None:
            gdf = gpd.read_file(vector_file)
            if gdf.crs is None:
                gdf = gdf.set_crs("EPSG:4326")
            gdf = gdf.to_crs(ref_crs)
            shapes = [(geom, 1) for geom in gdf.geometry if geom is not None and not geom.is_empty]
            mask = rasterize(shapes=shapes, out_shape=(height, width), transform=transform, fill=0, dtype="uint8")
        else:
            mask = np.ones((height, width), dtype="uint8")

        count = np.zeros((height, width), dtype="float32")
        total = float(len(file_list))
        for p in file_list:
            with rasterio.open(p) as src:
                arr = src.read(1)
                valid = np.isfinite(arr)
                if src.nodata is not None:
                    valid = valid & (arr != src.nodata)
                count[valid] += 1.0

        frac = (count / total).astype("float32")
        frac[mask == 0] = float(nodata)

        out_dir = in_dir.resolve()
        out_dir.mkdir(parents=True, exist_ok=True)

        out_count_path = out_dir / f"valid_count_{cfg.index}_{cfg.year}.tif"
        out_profile = profile.copy()
        out_profile.update(dtype="float32", count=1, nodata=float(nodata))
        out_profile = sanitize_rasterio_profile_for_write(out_profile, context=f"count_valid count {cfg.index} {cfg.year}")
        with rasterio.open(out_count_path, "w", **out_profile) as dst:
            dst.write(frac, 1)

        out_values_path = out_dir / f"valid_values_{cfg.index}_{cfg.year}.tif"
        if not out_values_path.exists():
            out_profile2 = profile.copy()
            out_profile2.update(count=len(file_list), nodata=float(nodata))
            out_profile2 = sanitize_rasterio_profile_for_write(out_profile2, context=f"count_valid values {cfg.index} {cfg.year}")
            with rasterio.open(out_values_path, "w", **out_profile2) as dst:
                for i, p in enumerate(file_list, start=1):
                    with rasterio.open(p) as src:
                        arr = src.read(1)
                        arr = arr.astype(out_profile2["dtype"], copy=False)
                        arr = arr.copy()
                        arr[mask == 0] = float(nodata)
                        dst.write(arr, i)

        return {
            "workdir": workdir,
            "year": cfg.year,
            "frequency": cfg.frequency,
            "overlap": cfg.overlap,
            "index": cfg.index,
            "files_counted": len(file_list),
            "out_valid_count": str(out_count_path),
            "out_valid_values": str(out_values_path),
            "mode": "cpu",
        }

    def _gpu_run(self, *, workdir: str, cfg: CountValidConfig) -> Dict[str, Any]:
        # Lazy import GeoStack only when explicitly enabled.
        from geostack.raster import Raster
        from geostack.vector import Vector
        from geostack.runner import runScript
        from geostack.core import ProjectionParameters

        dataDir = f"{workdir}/mosaic_imageries"
        in_dir = Path(dataDir) / (f"overlap_{cfg.frequency * 2}day" if cfg.overlap else f"{cfg.frequency}day")
        fileList = list(in_dir.glob(f"merged_{cfg.index}_{cfg.year}_doy*.tif"))
        fileList = sorted(fileList, key=lambda s: int(str(s.name).split(".")[0].split("doy")[1]))
        logging.info(f"GPU mode enabled for count_valid; found {len(fileList)} files to process in {in_dir}")
        
        if not fileList:
            raise RuntimeError("No merged rasters found to count.")

        vectorFile = f"{workdir}/boundaries/administrative/district.shp"
        inpVec = Vector()
        inpVec.read(vectorFile)
        inpVec.setProjectionParameters(ProjectionParameters.from_epsg(4326))
        temp = inpVec.convert(ProjectionParameters.from_epsg(32750))

        outRaster = Raster(name="mask")
        outRaster.read(str(fileList[0]))
        rDim = outRaster.dimensions
        rasterised = temp.rasterise(abs(rDim.hx), script="output = 1;")
        rasterised.setProperty("name", "merged")

        baseRaster = Raster(name="base")
        baseRaster.read(str(fileList[0]))

        outpath = str(in_dir / f"valid_count_{cfg.index}_{cfg.year}.tif")

        if not Path(outpath).exists():
            output = Raster.init_with_raster("validCount", baseRaster)
            output.setAllCellValues(0.0)
            output.setVariableData("maxCount", len(fileList))
            script = "if (isValid_REAL(input)) { validCount += 1 / (validCount::maxCount) ;}"
            for rasterFile in fileList:
                raster = Raster(name="input")
                raster.read(str(rasterFile))
                runScript(script, [output, raster])
                del raster
            runScript("if (merged == 0 || isInvalid_REAL(merged)) {validCount = noData_REAL;}", [output, rasterised])
            output.write(outpath)

        outpath2 = str(in_dir / f"valid_values_{cfg.index}_{cfg.year}.tif")
        if not Path(outpath2).exists():
            output = Raster("validValues")
            dims = baseRaster.getRasterDimensions().to_dict()
            dims["dim"].update({"nz": len(fileList)})
            output.init(
                nx=dims["dim"]["nx"],
                ny=dims["dim"]["ny"],
                nz=dims["dim"]["nz"],
                hx=dims["dim"]["hx"],
                hy=dims["dim"]["hy"],
                hz=dims["dim"]["hz"],
                ox=dims["dim"]["ox"],
                oy=dims["dim"]["oy"],
                oz=dims["dim"]["oz"],
            )
            output.setProjectionParameters(baseRaster.getProjectionParameters())
            script = "UINT loc = (UINT)input::index; validValues[loc] = input;"
            for i, rasterFile in enumerate(fileList):
                raster = Raster(name="input")
                raster.read(str(rasterFile))
                raster.setVariableData("index", i)
                dummy = Raster.init_with_raster("dummy", baseRaster)
                runScript(script, [dummy, output, raster])
                del raster
            output.write(outpath2)

        return {"mode": "gpu", "out_valid_count": outpath, "out_valid_values": outpath2}


