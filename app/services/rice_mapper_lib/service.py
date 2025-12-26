from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import RiceMapperPaths, merge_inference_shards_to_tifs, run_inference_slice, run_timeseries_slice
from app.services import config_store


@dataclass(frozen=True)
class RiceMapperRunConfig:
    """
    Shared config for rice-mapper style runs.
    """

    bali_base_dir: str = "/app/data"
    aoi: Optional[str] = None  # single AOI name for inference/training
    extra_env: Optional[Dict[str, str]] = None


class RiceTrainingService:
    """
    Library-style wrapper around `app/rice-mapper/main_ML.py`.
    """

    def __init__(self, *, logger: Optional[Any] = None):
        self.logger = logger

    def run(self, *, cfg: RiceMapperRunConfig) -> Dict[str, Any]:
        base = str(cfg.bali_base_dir)
        # Training logic is not yet fully ported (main_ML.py is large). For now we keep training disabled.
        # This class remains as a placeholder so orchestrator can still call it if needed.
        aoi = cfg.aoi or config_store.get_str("BALI_AOI_NAMES", "Tabanan").split(",")[0].strip() or "Tabanan"
        raise RuntimeError(
            "Rice training is not yet migrated to library-style modules. "
            "Please keep `include_training=false` for now."
        )


class RiceInferenceService:
    """
    Library-style wrapper around the existing rice-mapper inference scripts.

    We keep behavior compatible with the current pipeline:
      - run_timeseries_slices.py
      - run_inference_slice.py
      - merge_inference_to_tif.py
      - (optional) main_ndvi.py / main_lswi.py / main_DEM.py
    """

    def __init__(self, *, logger: Optional[Any] = None):
        self.logger = logger

    def run(self, *, cfg: RiceMapperRunConfig, steps: List[Dict[str, Any]]) -> Dict[str, Any]:
        base = str(cfg.bali_base_dir)
        env = {"BALI_BASE_DIR": base}
        if cfg.extra_env:
            env.update({k: str(v) for k, v in cfg.extra_env.items()})
        os.environ.update(env)

        aoi = cfg.aoi or config_store.get_str("BALI_AOI_NAMES", "Tabanan").split(",")[0].strip() or "Tabanan"
        paths = RiceMapperPaths(base_dir=base, aoi_names=[aoi])

        executed: List[Dict[str, Any]] = []
        for step in steps or []:
            step_type = str(step.get("type") or step.get("name") or "").strip()
            step_cfg = step.get("config") or {}

            if step_type == "timeseries":
                idx = int(step_cfg.get("index", 0))
                aoi2 = str(step_cfg.get("aoi") or aoi)
                p2 = RiceMapperPaths(base_dir=base, aoi_names=[aoi2])
                outp = run_timeseries_slice(paths=p2, slice_idx=idx, logger=self.logger)
                res_ok = True if outp else True
            elif step_type == "inference":
                idx = int(step_cfg.get("index", 0))
                aoi2 = str(step_cfg.get("aoi") or aoi)
                p2 = RiceMapperPaths(base_dir=base, aoi_names=[aoi2])
                outp = run_inference_slice(paths=p2, slice_id=idx, logger=self.logger)
                res_ok = True if outp else False
            elif step_type == "merge":
                aoi2 = str(step_cfg.get("aoi") or aoi)
                p2 = RiceMapperPaths(base_dir=base, aoi_names=[aoi2])
                outs = merge_inference_shards_to_tifs(paths=p2, logger=self.logger)
                res_ok = True if outs else False
            else:
                # Unknown steps are skipped (keeps backward compatibility)
                executed.append({"type": step_type, "ok": True, "skipped": True})
                continue

            if not res_ok:
                raise RuntimeError(f"Rice inference step failed: {step_type}")
            executed.append({"type": step_type, "ok": True})

        # Return a best-effort output inventory (final inference GeoTIFFs)
        out_infer_dir = Path(base) / "results" / "inference"
        outputs: List[str] = []
        if out_infer_dir.exists():
            outputs = [str(p) for p in sorted(out_infer_dir.glob("*.tif"))]

        return {"ok": True, "executed": executed, "outputs": outputs}


