from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Union

from .indices import IndicesConfig, IndicesService
from .mosaic import HLSMosaicer, MosaicConfig
from .merge import MergeConfig, MergeService
from .count_valid import CountValidConfig, CountValidService
from .utils import ensure_opencl_disabled_if_needed, normalize_aoi_names, normalize_workdir


@dataclass(frozen=True)
class RSPreprocessConfig:
    workdir: str = "/app/data"
    # Where Step-1 HLS/ECO tiles are stored (flat layout), one or more roots:
    #   <dir>/<YYYY>/HLS.<S30|L30>....<band>.tif
    # If provided, mosaicking reads from these locations and does NOT require staging
    # <workdir>/<S30|L30>/<YYYYDDD>/ directories.
    hls_input_dirs: Optional[List[str]] = None
    year: int = 2024
    sensor: str = "sentinel30"
    frequency: int = 30
    overlap: bool = False
    # Which index(es) to merge/count-valid for.
    # Note: the "indices" step computes both NDVI and LSWI already; this controls downstream merge/count_valid.
    index: Union[str, Sequence[str]] = "NDVI"
    outdir: str = "mosaic_imageries"
    steps: Optional[List[str]] = None  # ["mosaic","indices","merge","count_valid"]
    # Optional S1 pixel extraction inputs (Step 2 -> Step 3 prerequisite)
    s1_input_dirs: Optional[List[str]] = None
    aoi_names: Optional[List[str]] = None
    template_tif: Optional[str] = None
    district_shp: Optional[str] = None
    district_field: str = "district"
    # Crop daily HLS mosaics to AOI district bbox (WGS84 from district.shp); aligns with API bbox.
    clip_mosaic_to_aoi: bool = True


class RSPreprocessor:
    """
    High-level class used by orchestrator Step 2.

    This provides a single in-process API to run mosaicking, indices, merge and count_valid,
    replacing the previous mixture of shell scripts + direct script imports.
    """

    def __init__(self, *, logger: Optional[Any] = None):
        self.logger = logger
        self.mosaicer = HLSMosaicer(logger=logger)
        self.indices = IndicesService(logger=logger)
        self.merger = MergeService(logger=logger)
        self.counter = CountValidService(logger=logger)
        from .s1_pixels import S1PixelExtractor
        from .feature_parquet import FeatureParquetGenerator

        self.s1_extractor = S1PixelExtractor(logger=logger)
        self.feature_gen = FeatureParquetGenerator(logger=logger)

    def run(self, *, cfg: RSPreprocessConfig) -> Dict[str, Any]:
        ensure_opencl_disabled_if_needed()
        workdir = normalize_workdir(cfg.workdir)
        steps = cfg.steps or ["mosaic", "indices", "merge", "count_valid"]

        result: Dict[str, Any] = {"workdir": workdir, "year": int(cfg.year), "steps": steps, "outputs": {}}

        if "mosaic" in steps:
            # For parity with the historical pipeline, always attempt both sensors (S30 + L30)
            # when HLS provides them; missing inputs are handled as no-ops.
            out_mosaic: Dict[str, Any] = {}
            aoi_for_mosaic = normalize_aoi_names(cfg.aoi_names)
            for sensor_code in ("S30", "L30"):
                mcfg = MosaicConfig(
                    sensor=sensor_code,
                    workdir=workdir,
                    input_hls_dirs=list(cfg.hls_input_dirs or []),
                    clip_to_aoi=bool(cfg.clip_mosaic_to_aoi),
                    aoi_names=aoi_for_mosaic,
                    district_shp=cfg.district_shp,
                    district_field=str(cfg.district_field or "district"),
                )
                out_mosaic[sensor_code] = self.mosaicer.mosaic_year(sensor=sensor_code, year=int(cfg.year), cfg=mcfg)
            result["outputs"]["mosaic"] = out_mosaic

        if "indices" in steps:
            icfg = IndicesConfig(workdir=workdir, year=int(cfg.year))
            out = {"ndvi": None, "lswi": None}
            # Compute both indices; caller may only use one downstream, but it keeps parity with the old scripts.
            out["ndvi"] = self.indices.compute_ndvi(cfg=icfg)
            out["lswi"] = self.indices.compute_lswi(cfg=icfg)
            result["outputs"]["indices"] = out

        # Normalize index list for downstream operations
        if isinstance(cfg.index, (list, tuple, set)):
            index_list = [str(x).strip().upper() for x in cfg.index if str(x).strip()]
        else:
            index_list = [str(cfg.index).strip().upper()] if str(cfg.index).strip() else []
        if not index_list:
            index_list = ["NDVI", "LSWI"]

        aoi_merge = normalize_aoi_names(cfg.aoi_names)

        if "merge" in steps:
            if len(index_list) == 1:
                mcfg2 = MergeConfig(
                    workdir=workdir,
                    year=int(cfg.year),
                    frequency=int(cfg.frequency),
                    overlap=bool(cfg.overlap),
                    outdir=str(cfg.outdir),
                    index=str(index_list[0]),
                    aoi_names=aoi_merge,
                    district_field=str(cfg.district_field or "district"),
                )
                result["outputs"]["merge"] = self.merger.merge_year(cfg=mcfg2)
            else:
                out_merge: Dict[str, Any] = {}
                for idx in index_list:
                    mcfg2 = MergeConfig(
                        workdir=workdir,
                        year=int(cfg.year),
                        frequency=int(cfg.frequency),
                        overlap=bool(cfg.overlap),
                        outdir=str(cfg.outdir),
                        index=str(idx),
                        aoi_names=aoi_merge,
                        district_field=str(cfg.district_field or "district"),
                    )
                    out_merge[str(idx)] = self.merger.merge_year(cfg=mcfg2)
                result["outputs"]["merge"] = out_merge

        if "count_valid" in steps:
            try:
                if len(index_list) == 1:
                    ccfg = CountValidConfig(
                        workdir=workdir,
                        year=int(cfg.year),
                        frequency=int(cfg.frequency),
                        overlap=bool(cfg.overlap),
                        index=str(index_list[0]),
                        mosaic_outdir=str(cfg.outdir),
                        aoi_names=aoi_merge,
                        district_field=str(cfg.district_field or "district"),
                    )
                    result["outputs"]["count_valid"] = self.counter.run(cfg=ccfg)
                else:
                    out_cv: Dict[str, Any] = {}
                    for idx in index_list:
                        ccfg = CountValidConfig(
                            workdir=workdir,
                            year=int(cfg.year),
                            frequency=int(cfg.frequency),
                            overlap=bool(cfg.overlap),
                            index=str(idx),
                            mosaic_outdir=str(cfg.outdir),
                            aoi_names=aoi_merge,
                            district_field=str(cfg.district_field or "district"),
                        )
                        out_cv[str(idx)] = self.counter.run(cfg=ccfg)
                    result["outputs"]["count_valid"] = out_cv
            except RuntimeError as e:
                if self.logger:
                    self.logger.warning(f"count_valid skipped: {e}")
                result["outputs"]["count_valid"] = {"ok": False, "reason": str(e)}

        if "s1_extraction" in steps or "s1_pixels" in steps:
            from .s1_pixels import S1PixelExtractionConfig

            s1_cfg = S1PixelExtractionConfig(
                workdir=workdir,
                s1_input_dirs=cfg.s1_input_dirs,
                year=int(cfg.year),
                aoi_names=aoi_merge,
                template_tif=cfg.template_tif,
                district_shp=cfg.district_shp,
                district_field=str(cfg.district_field or "district"),
                require_input=False,
            )
            try:
                result["outputs"]["s1_extraction"] = self.s1_extractor.run(cfg=s1_cfg)
            except RuntimeError as e:
                if self.logger:
                    self.logger.warning(f"s1_extraction skipped: {e}")
                result["outputs"]["s1_extraction"] = {"ok": False, "reason": str(e)}

        if "feature_parquet" in steps:
            from .feature_parquet import FeatureParquetConfig

            fp_cfg = FeatureParquetConfig(
                workdir=workdir,
                year=int(cfg.year),
                aoi_names=aoi_merge,
                template_tif=cfg.template_tif,
                district_shp=cfg.district_shp,
                district_field=str(cfg.district_field or "district"),
                frequency=int(cfg.frequency),
                require_inputs=False,
            )
            try:
                result["outputs"]["feature_parquet"] = self.feature_gen.run(cfg=fp_cfg)
            except RuntimeError as e:
                if self.logger:
                    self.logger.warning(f"feature_parquet skipped: {e}")
                result["outputs"]["feature_parquet"] = {"ok": False, "reason": str(e)}

        return result

