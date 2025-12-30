from __future__ import annotations

import os
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import RiceMapperPaths, merge_inference_shards_to_tifs, run_inference_slice, run_timeseries_slice, build_id_slices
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

    def __init__(self, *, logger: Optional[Any] = None):
        self.logger = logger

    def run(self, *, cfg: RiceMapperRunConfig) -> Dict[str, Any]:
        base = str(cfg.bali_base_dir)
        env = {"BALI_BASE_DIR": base}
        if cfg.extra_env:
            env.update({k: str(v) for k, v in cfg.extra_env.items()})
        os.environ.update(env)

        aoi = cfg.aoi or config_store.get_str("BALI_AOI_NAMES", "Tabanan").split(",")[0].strip() or "Tabanan"
        paths = RiceMapperPaths(base_dir=base, aoi_names=[aoi])

        from .models import train_xgb_rice_model
        from .models.train_xgb_rice_model import TrainXGBConfig

        label_col = config_store.get_str("TRAIN_LABEL_COL", "label")
        max_rows = config_store.get_int("TRAIN_MAX_ROWS", 0) or None

        s1_pixels = config_store.get_str("TRAIN_S1_PIXELS_PARQUET", "")
        ndvi = config_store.get_str("TRAIN_NDVI_PARQUET", "")
        lswi = config_store.get_str("TRAIN_LSWI_PARQUET", "")
        dem = config_store.get_str("TRAIN_DEM_PARQUET", "")
        model_out = config_store.get_str("XGB_MODEL_PATH", "")
        # If a model already exists, skip retraining and reuse it directly.
        existing_model = Path(model_out) if model_out else (paths.results_dir / "model" / "xgb_rice_model.joblib")
        if existing_model.exists():
            if self.logger:
                self.logger.info(f"[rice_mapper_lib] training: reuse existing model {existing_model}")
            return {"model_path": str(existing_model), "skipped_training": True}

        params_raw = config_store.get_str("TRAIN_XGB_PARAMS", "")
        xgb_params = None
        if params_raw:
            try:
                xgb_params = json.loads(params_raw)
            except Exception:
                xgb_params = None

        train_cfg = TrainXGBConfig(
            paths=paths,
            s1_pixels_parquet=s1_pixels or None,
            ndvi_parquet=ndvi or None,
            lswi_parquet=lswi or None,
            dem_parquet=dem or None,
            label_col=label_col,
            model_out=model_out or None,
            max_rows=max_rows,
            xgb_params=xgb_params,
        )
        out = train_xgb_rice_model(cfg=train_cfg, logger=self.logger)
        return out


class RiceInferenceService:
    """

    The current pipeline:
      - build_id_slices.py (creates slice_XXXX.parquet files - PREREQUISITE)
      - run_timeseries_slices.py (processes each slice)
      - run_inference_slice.py (runs ML model on each timeseries slice)
      - merge_inference_to_tif.py (merges all inference shards into final GeoTIFFs)
      - (optional) main_ndvi.py / main_lswi.py / main_DEM.py
    
    Prerequisites:
      - S1 pixels dataset must exist at: <base_dir>/results/s1_pixels_<AOI>_ds/
        This is typically created by Step 2 (RS Preprocessing) or a pairs extraction step.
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

            if step_type == "build_id_slices":
                # Build ID slices: prerequisite step that creates slice_XXXX.parquet files
                aoi2 = str(step_cfg.get("aoi") or aoi)
                p2 = RiceMapperPaths(base_dir=base, aoi_names=[aoi2])
                num_slices = int(step_cfg.get("num_slices", 90))
                result = build_id_slices(
                    paths=p2,
                    num_slices=num_slices,
                    logger=self.logger
                )
                res_ok = bool(result.get("slices_created", 0) > 0)
                executed.append({"type": step_type, "ok": res_ok, "result": result})
                if not res_ok:
                    raise RuntimeError(f"Rice inference step failed: {step_type} - no slices created")
                continue
            elif step_type == "timeseries":
                idx = int(step_cfg.get("index", 0))
                aoi2 = str(step_cfg.get("aoi") or aoi)
                p2 = RiceMapperPaths(base_dir=base, aoi_names=[aoi2])
                outp = run_timeseries_slice(paths=p2, slice_idx=idx, logger=self.logger)
                res_ok = True if outp else True
            elif step_type == "inference":
                idx = int(step_cfg.get("index", 0))
                aoi2 = str(step_cfg.get("aoi") or aoi)
                p2 = RiceMapperPaths(base_dir=base, aoi_names=[aoi2])
                model_path = step_cfg.get("xgb_model_path") or config_store.get_str("XGB_MODEL_PATH", "")
                model_path = model_path if str(model_path).strip() else None
                outp = run_inference_slice(paths=p2, slice_id=idx, xgb_model_path=model_path, logger=self.logger)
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


def generate_inference_steps_for_all_slices(
    *,
    aoi: str,
    num_slices: int = 90,
    include_build_id_slices: bool = True,
) -> List[Dict[str, Any]]:
    """
    Helper function to generate inference steps for all slices.
    
    This is useful when you want to process all slices (0 to num_slices-1)
    instead of just slice 0.
    
    Args:
        aoi: AOI name (e.g., "Tabanan", "Gianyar")
        num_slices: Number of slices to process (default: 90)
        include_build_id_slices: Whether to include build_id_slices step (default: True)
    
    Returns:
        List of step dictionaries ready to pass to RiceInferenceService.run()
    
    Example:
        steps = generate_inference_steps_for_all_slices(aoi="Tabanan", num_slices=90)
        svc = RiceInferenceService(logger=logger)
        svc.run(cfg=cfg, steps=steps)
    """
    steps: List[Dict[str, Any]] = []
    
    if include_build_id_slices:
        steps.append({
            "name": "build_id_slices",
            "type": "build_id_slices",
            "config": {"aoi": aoi, "num_slices": num_slices}
        })
    
    # Generate timeseries steps for all slices
    for i in range(num_slices):
        steps.append({
            "name": f"timeseries_{i:04d}",
            "type": "timeseries",
            "config": {"index": i, "aoi": aoi}
        })
    
    # Generate inference steps for all slices
    for i in range(num_slices):
        steps.append({
            "name": f"inference_{i:04d}",
            "type": "inference",
            "config": {"index": i, "aoi": aoi}
        })
    
    # Merge step (runs once at the end)
    steps.append({
        "name": "merge",
        "type": "merge",
        "config": {}
    })
    
    return steps
