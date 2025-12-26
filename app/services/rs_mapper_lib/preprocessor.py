from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .indices import IndicesConfig, IndicesService
from .mosaic import HLSMosaicer, MosaicConfig
from .merge import MergeConfig, MergeService
from .count_valid import CountValidConfig, CountValidService
from .utils import ensure_opencl_disabled_if_needed, normalize_workdir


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
    index: str = "NDVI"
    outdir: str = "mosaic_imageries"
    steps: Optional[List[str]] = None  # ["mosaic","indices","merge","count_valid"]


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

    def run(self, *, cfg: RSPreprocessConfig) -> Dict[str, Any]:
        ensure_opencl_disabled_if_needed()
        workdir = normalize_workdir(cfg.workdir)
        steps = cfg.steps or ["mosaic", "indices", "merge", "count_valid"]

        result: Dict[str, Any] = {"workdir": workdir, "year": int(cfg.year), "steps": steps, "outputs": {}}

        if "mosaic" in steps:
            # For parity with the historical pipeline, always attempt both sensors (S30 + L30)
            # when HLS provides them; missing inputs are handled as no-ops.
            out_mosaic: Dict[str, Any] = {}
            for sensor_code in ("S30", "L30"):
                mcfg = MosaicConfig(
                    sensor=sensor_code,
                    workdir=workdir,
                    input_hls_dirs=list(cfg.hls_input_dirs or []),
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

        if "merge" in steps:
            mcfg2 = MergeConfig(workdir=workdir, year=int(cfg.year), frequency=int(cfg.frequency), overlap=bool(cfg.overlap), outdir=str(cfg.outdir), index=str(cfg.index))
            result["outputs"]["merge"] = self.merger.merge_year(cfg=mcfg2)

        if "count_valid" in steps:
            ccfg = CountValidConfig(workdir=workdir, year=int(cfg.year), frequency=int(cfg.frequency), overlap=bool(cfg.overlap), index=str(cfg.index))
            result["outputs"]["count_valid"] = self.counter.run(cfg=ccfg)

        return result


