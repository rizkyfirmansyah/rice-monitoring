from __future__ import annotations

import argparse
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

from .utils import is_truthy, normalize_aoi_names, normalize_workdir
from .utils import sanitize_rasterio_profile_for_write
from .merge import require_merged_index_rasters, valid_values_output_dir
from app.services import config_store
import logging

@dataclass(frozen=True)
class CountValidConfig:
    workdir: str = "/app/data"
    year: int = 2024
    frequency: int = 30
    overlap: bool = False
    index: str = "NDVI"
    # Must match MergeConfig.outdir (where merge_year writes merged_*_doy*.tif).
    mosaic_outdir: str = "mosaic_imageries"
    min_merged_rasters: int = 1
    aoi_names: Optional[List[str]] = None
    district_field: str = "district"


class CountValidService:
    """
    CPU-first implementation of valid_count/valid_values generation.
    Uses GeoStack only when ENABLE_GPU=1 (lazy import).
    """

    def __init__(self, *, logger: Optional[Any] = None):
        self.logger = logger

    def run(self, *, cfg: CountValidConfig) -> Dict[str, Any]:
        workdir = normalize_workdir(cfg.workdir)
        merged_paths = require_merged_index_rasters(
            workdir=workdir,
            year=int(cfg.year),
            frequency=int(cfg.frequency),
            overlap=bool(cfg.overlap),
            index=str(cfg.index),
            outdir=str(cfg.mosaic_outdir),
            min_count=int(cfg.min_merged_rasters),
        )

        enable_gpu = config_store.get_bool("ENABLE_GPU", False)
        if enable_gpu:
            try:
                return self._gpu_run(workdir=workdir, cfg=cfg, merged_paths=merged_paths)
            except Exception as e:
                if self.logger:
                    self.logger.warning(f"count_valid GPU failed; falling back to CPU: {e}")
        return self._cpu_run(workdir=workdir, cfg=cfg, merged_paths=merged_paths)

    def _cpu_run(
        self,
        *,
        workdir: str,
        cfg: CountValidConfig,
        merged_paths: List[Path],
    ) -> Dict[str, Any]:
        import rasterio
        from rasterio.warp import Resampling, reproject
        from rasterio.features import rasterize
        import geopandas as gpd

        # modification over the original code: https://github.com/csiro/wri-rs-mapper/blob/main/count_valid.py#L32 with default running in CPU mode
        in_dir = valid_values_output_dir(
            workdir=workdir,
            frequency=int(cfg.frequency),
            overlap=bool(cfg.overlap),
            outdir=str(cfg.mosaic_outdir),
        )
        file_list = list(merged_paths)
        logging.info(f"CPU mode enabled for count_valid; found {len(file_list)} files to process in {in_dir}")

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
            aoi_norm = normalize_aoi_names(cfg.aoi_names) or []
            if aoi_norm and str(cfg.district_field) in gdf.columns:
                wanted = {" ".join(str(x).strip().lower().split()) for x in aoi_norm if str(x).strip()}
                if wanted:
                    gdf_f = gdf[
                        gdf[str(cfg.district_field)]
                        .astype(str)
                        .map(lambda v: " ".join(str(v).strip().lower().split()))
                        .isin(wanted)
                    ]
                    if gdf_f.empty:
                        raise RuntimeError(
                            f"AOI filter matched zero districts in count_valid: aoi_names={aoi_norm}, "
                            f"district_field={cfg.district_field!r}, shapefile={vector_file}. "
                            "Check AOI names exactly match district attributes."
                        )
                    gdf = gdf_f
            shapes = [(geom, 1) for geom in gdf.geometry if geom is not None and not geom.is_empty]
            if not shapes:
                raise RuntimeError(
                    f"count_valid AOI mask is empty (no valid geometries): shapefile={vector_file}, aoi_names={aoi_norm}"
                )
            mask = rasterize(shapes=shapes, out_shape=(height, width), transform=transform, fill=0, dtype="uint8")
            if not bool(mask.any()):
                if self.logger:
                    self.logger.error(
                        "count_valid AOI mask has zero overlap with raster grid; "
                        "falling back to full-scene mask for this run. "
                        f"shapefile={vector_file}, aoi_names={aoi_norm}, "
                        f"ref_crs={ref_crs}, ref_shape=({height},{width}). "
                        "Check CRS/extents and AOI selection."
                    )
                mask = np.ones((height, width), dtype="uint8")
        else:
            mask = np.ones((height, width), dtype="uint8")

        count = np.zeros((height, width), dtype="float32")
        total = float(len(file_list))
        for p in file_list:
            with rasterio.open(p) as src:
                arr = src.read(1)
                # Some merged rasters can differ by 1-2 pixels (or transform/crs) across DOY.
                # Align every raster to the first reference grid to avoid boolean-index shape crashes.
                if (
                    arr.shape != (height, width)
                    or src.crs != ref_crs
                    or src.transform != transform
                ):
                    if self.logger:
                        self.logger.warning(
                            "[rs_mapper_lib] count_valid: aligning raster to reference grid: "
                            f"path={p} src_shape={arr.shape} ref_shape={(height, width)} "
                            f"src_crs={src.crs} ref_crs={ref_crs}"
                        )
                    aligned = np.full((height, width), float(nodata), dtype="float32")
                    reproject(
                        source=arr,
                        destination=aligned,
                        src_transform=src.transform,
                        src_crs=src.crs,
                        dst_transform=transform,
                        dst_crs=ref_crs,
                        resampling=Resampling.nearest,
                        src_nodata=src.nodata,
                        dst_nodata=float(nodata),
                    )
                    arr = aligned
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
        out_profile2 = profile.copy()
        out_profile2.update(count=len(file_list), nodata=float(nodata))
        out_profile2 = sanitize_rasterio_profile_for_write(out_profile2, context=f"count_valid values {cfg.index} {cfg.year}")
        out_values_tmp = Path(str(out_values_path) + ".part")
        if out_values_tmp.exists():
            try:
                out_values_tmp.unlink()
            except Exception:
                pass
        with rasterio.open(out_values_tmp, "w", **out_profile2) as dst:
            for i, p in enumerate(file_list, start=1):
                with rasterio.open(p) as src:
                    arr = src.read(1)
                    if (
                        arr.shape != (height, width)
                        or src.crs != ref_crs
                        or src.transform != transform
                    ):
                        aligned = np.full((height, width), float(nodata), dtype="float32")
                        reproject(
                            source=arr,
                            destination=aligned,
                            src_transform=src.transform,
                            src_crs=src.crs,
                            dst_transform=transform,
                            dst_crs=ref_crs,
                            resampling=Resampling.nearest,
                            src_nodata=src.nodata,
                            dst_nodata=float(nodata),
                        )
                        arr = aligned
                    arr = arr.astype(out_profile2["dtype"], copy=False)
                    arr = arr.copy()
                    arr[mask == 0] = float(nodata)
                    dst.write(arr, i)
        os.replace(out_values_tmp, out_values_path)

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

    def _gpu_run(
        self,
        *,
        workdir: str,
        cfg: CountValidConfig,
        merged_paths: List[Path],
    ) -> Dict[str, Any]:
        # Lazy import GeoStack only when explicitly enabled.
        from geostack.raster import Raster
        from geostack.vector import Vector
        from geostack.runner import runScript
        from geostack.core import ProjectionParameters

        in_dir = valid_values_output_dir(
            workdir=workdir,
            frequency=int(cfg.frequency),
            overlap=bool(cfg.overlap),
            outdir=str(cfg.mosaic_outdir),
        )
        fileList = list(merged_paths)
        logging.info(f"GPU mode enabled for count_valid; found {len(fileList)} files to process in {in_dir}")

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


def main() -> None:
    p = argparse.ArgumentParser(
        description="Build valid_count_*.tif and valid_values_*.tif from merged_*_doy*.tif (CPU/GPU via ENABLE_GPU)."
    )
    p.add_argument(
        "--workdir",
        default=os.environ.get("BALI_BASE_DIR", "/app/data"),
        help="Project root containing mosaic_imageries/ (default: BALI_BASE_DIR or /app/data)",
    )
    p.add_argument("--year", type=int, default=int(os.environ.get("DATA_YEAR", "2025")))
    p.add_argument("--frequency", type=int, default=30)
    p.add_argument("--overlap", action="store_true")
    p.add_argument(
        "--index",
        default="NDVI",
        choices=["NDVI", "NDWI", "LSWI", "mNDWI"],
        help="Spectral index (must match merged_<INDEX>_<year>_doy*.tif naming)",
    )
    p.add_argument(
        "--mosaic-outdir",
        default=os.environ.get("RS_MOSAIC_OUTDIR", "mosaic_imageries"),
        help="Subdir under workdir where merge_year writes merged_* (must match MergeConfig.outdir)",
    )
    p.add_argument(
        "--min-merged",
        type=int,
        default=int(os.environ.get("COUNT_VALID_MIN_MERGED", "1")),
        help="Minimum merged rasters required before processing",
    )
    args = p.parse_args()
    svc = CountValidService()
    out = svc.run(
        cfg=CountValidConfig(
            workdir=str(args.workdir),
            year=int(args.year),
            frequency=int(args.frequency),
            overlap=bool(args.overlap),
            index=str(args.index),
            mosaic_outdir=str(args.mosaic_outdir),
            min_merged_rasters=int(args.min_merged),
        )
    )
    print(out)


if __name__ == "__main__":
    main()

