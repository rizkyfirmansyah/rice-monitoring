from __future__ import annotations

import os
import json
import ast
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed, wait, FIRST_COMPLETED

from .models.model_signature import (
    build_training_signature,
    compute_model_key,
    keyed_model_path,
)
from .models import (
    RiceMapperPaths,
    merge_inference_shards_to_tifs,
    merge_inference_to_tif,
    run_inference_slice,
    run_timeseries_slice,
    build_id_slices,
    run_prep_inference,
    run_pairs_from_index_csv,
    prepare_pairs,
    PreparePairsConfig,
    build_s1_training_data,
    BuildS1TrainingConfig,
    reproject_s1_to_template,
    extract_vv_vh_regrid,
    ReprojectS1Config,
    ExtractVVVHConfig,
    run_phenology_classification,
    PhenologyThresholds,
)
from app.services import config_store
from app.services.rs_mapper_lib.count_valid import CountValidConfig, CountValidService
from app.services.rs_mapper_lib.merge import MergeConfig, MergeService


@dataclass(frozen=True)
class RiceMapperRunConfig:
    """
    Shared config for rice-mapper style runs.
    """

    bali_base_dir: str = "/app/data"
    aoi: Optional[str] = None  # single AOI name for inference/training
    extra_env: Optional[Dict[str, str]] = None
    # Pinned from prior rice_training job metadata / orchestrator resolution (Step 3).
    pinned_xgb_model_path: Optional[str] = None
    # Effective training params fingerprint (orchestrator builds from Step 1/2 + AOI).
    training_signature: Optional[Dict[str, Any]] = None
    model_key: Optional[str] = None  # if set, must match training_signature hash from orchestrator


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
        data_year = int(config_store.get_int("DATA_YEAR", 2024))

        if cfg.training_signature is not None:
            sig = dict(cfg.training_signature)
        else:
            sig = build_training_signature(
                aoi_names=[aoi],
                data_year=data_year,
                rs_preprocessing_config=None,
                label_col=label_col,
                extra=None,
            )
        model_key = str(cfg.model_key).strip() if cfg.model_key else compute_model_key(sig)
        keyed_path = keyed_model_path(paths.results_dir, paths.aoi_slug, model_key)
        keyed_path.parent.mkdir(parents=True, exist_ok=True)

        s1_pixels = config_store.get_str("TRAIN_S1_PIXELS_PARQUET", "")
        ndvi = config_store.get_str("TRAIN_NDVI_PARQUET", "")
        lswi = config_store.get_str("TRAIN_LSWI_PARQUET", "")
        dem = config_store.get_str("TRAIN_DEM_PARQUET", "")
        model_out_env = config_store.get_str("XGB_MODEL_PATH", "") or config_store.get_str("BALI_OUT_XGB_MODEL", "")

        default_unkeyed = paths.results_dir / "models_v4" / f"xgb_rice_model_{paths.aoi_slug}.joblib"
        legacy_model = paths.results_dir / "model" / "xgb_rice_model.joblib"

        def _reuse_payload(path: Path) -> Dict[str, Any]:
            return {
                "model_path": str(path),
                "model_key": model_key,
                "training_signature": sig,
                "skipped_training": True,
            }

        # 1) Explicit env model path (operator override)
        if model_out_env and str(model_out_env).strip():
            p = Path(str(model_out_env).strip())
            if p.exists():
                if self.logger:
                    self.logger.info(f"[rice_mapper_lib] training: reuse env model path {p}")
                return _reuse_payload(p)

        # 2) Keyed artifact for this signature
        if keyed_path.exists():
            if self.logger:
                self.logger.info(f"[rice_mapper_lib] training: reuse keyed model {keyed_path}")
            return _reuse_payload(keyed_path)

        # 3) Legacy unkeyed AOI default (backward compatibility)
        if default_unkeyed.exists():
            if self.logger:
                self.logger.info(f"[rice_mapper_lib] training: reuse unkeyed AOI model {default_unkeyed}")
            return _reuse_payload(default_unkeyed)

        # 4) Single global legacy file (last resort before training)
        if legacy_model.exists():
            if self.logger:
                self.logger.info(f"[rice_mapper_lib] training: reuse legacy global model {legacy_model}")
            return _reuse_payload(legacy_model)

        params_raw = config_store.get_str("TRAIN_XGB_PARAMS", "")
        xgb_params = None
        if params_raw:
            try:
                xgb_params = json.loads(params_raw)
            except Exception:
                xgb_params = None

        def _parquet_has_col(p: Path, col: str) -> bool:
            if not p.exists():
                return False
            try:
                import importlib
                pas_ds = importlib.import_module("pyarrow.dataset")

                dset = pas_ds.dataset(str(p), format="parquet")
                names = set(dset.schema.names or [])
                if col in names:
                    return True
                # Hive-partitioned datasets: top-level schema may only list partition fields.
                frags = list(dset.get_fragments())
                if frags:
                    phys = frags[0].physical_schema
                    return col in set(phys.names or [])
            except Exception:
                return False
            return False

        def _parquet_has_any_label_col(p: Path) -> bool:
            # Training requires one of these columns to derive y.
            for c in ("label", "class", "rice", "is_rice", "target", "y"):
                if _parquet_has_col(p, c):
                    return True
            return False

        infer_s1_ds = paths.results_dir / f"s1_pixels_{paths.aoi_slug}_ds"
        legacy_s1_parquet = paths.data_dir / "s1_pixels_by_gridid.parquet"

        if s1_pixels and str(s1_pixels).strip():
            explicit = Path(str(s1_pixels).strip())
            if (
                explicit.exists()
                and not _parquet_has_col(explicit, "pixel_id")
                and _parquet_has_col(infer_s1_ds, "pixel_id")
            ):
                s1_pixels_path = infer_s1_ds
                if self.logger:
                    self.logger.warning(
                        f"[rice_mapper_lib] training: TRAIN_S1_PIXELS_PARQUET={explicit} has no 'pixel_id' column "
                        f"in Parquet schema; using inference dataset {infer_s1_ds} instead."
                    )
            else:
                s1_pixels_path = explicit
        elif _parquet_has_col(infer_s1_ds, "pixel_id"):
            # Prefer the same Parquet dataset Step 5 (run_pairs) writes for inference, so auto-train
            # does not read a stale data/s1_pixels_by_gridid.parquet that lacks pixel_id.
            s1_pixels_path = infer_s1_ds
            if self.logger:
                self.logger.info(
                    f"[rice_mapper_lib] training: S1 input {s1_pixels_path} (inference-aligned dataset)."
                )
        else:
            s1_pixels_path = legacy_s1_parquet

        auto_build_s1 = bool(config_store.get_bool("AUTO_BUILD_S1_TRAINING_IF_MISSING", True))
        s1_build_info = None

        s1_needs_rebuild = not s1_pixels_path.exists()
        if s1_pixels_path.exists():
            if not _parquet_has_col(s1_pixels_path, "pixel_id"):
                s1_needs_rebuild = True
            # Inference dataset (run_pairs output) is typically unlabeled. If chosen as training
            # source, force a labeled rebuild from AOI label rasters + VV/VH stacks.
            if not _parquet_has_any_label_col(s1_pixels_path):
                s1_needs_rebuild = True
                if self.logger:
                    self.logger.info(
                        f"[rice_mapper_lib] training: S1 input {s1_pixels_path} has no label/class column; "
                        "rebuilding labeled training parquet."
                    )

        # build_s1_training_data always writes a single file; never target a partitioned dataset directory.
        s1_build_out = (
            s1_pixels_path
            if s1_pixels_path.suffix.lower() == ".parquet"
            else legacy_s1_parquet
        )

        if s1_needs_rebuild and auto_build_s1:
            if self.logger:
                self.logger.info(
                    f"[rice_mapper_lib] training: missing or invalid S1 training input ({s1_pixels_path}); "
                    "building from labeled AOI rasters + VV/VH stacks."
                )
            s1_build_info = build_s1_training_data(
                cfg=BuildS1TrainingConfig(
                    paths=paths,
                    out_parquet=str(s1_build_out),
                    include_diff=bool(config_store.get_bool("BALI_INCLUDE_DIFF", True)),
                    erode_pixels=int(config_store.get_int("BALI_ERODE_PIXELS", 1)),
                    preview_n=int(config_store.get_int("BALI_PREVIEW_N", 10000)),
                ),
                logger=self.logger,
            )
            s1_pixels_path = Path(str(s1_build_info.get("output_parquet") or s1_build_out))

        train_cfg = TrainXGBConfig(
            paths=paths,
            s1_pixels_parquet=str(s1_pixels_path),
            ndvi_parquet=ndvi or None,
            lswi_parquet=lswi or None,
            dem_parquet=dem or None,
            label_col=label_col,
            model_out=str(keyed_path),
            max_rows=max_rows,
            xgb_params=xgb_params,
        )
        out = train_xgb_rice_model(cfg=train_cfg, logger=self.logger)
        if s1_build_info is not None:
            out["s1_training_build"] = s1_build_info
        out["model_key"] = model_key
        out["training_signature"] = sig
        return out


class RiceInferenceService:
    """
    Rice mapper inference pipeline (aligned with wri-rice-mapper workflow).

    Full pipeline order (equivalent to workflow.sh + prepInference.sh):

    1. Prep inference (this step):
       - DEM: regrid DEM+slope to template, mask by AOI → boundaries/dem/{AOI}_elev_slope.parquet
       - NDVI/LSWI: optional, via main_ndvi.py / main_lswi.py when scripts exist
    2. reproject_s1: regrid raw S1 to template → S1A/<year>_utm_grid_template/*.tif
    3. extract_vv_vh: split regridded S1 bands to VV/VH → S1A/<year>_utm_grid_template/{VV,VH}/*.tif
    4. prepare_pairs: match VV/VH files into results/pairs_index_<AOI>.csv
    5. run_pairs: iterate rows in results/pairs_index_<AOI>.csv and extract per-pixel VV/VH
       for AOI → results/s1_pixels_{AOI}_ds/
    6. build_id_slices: build pixel ID slices → results/id_slices_{AOI}/
    7. timeseries: 12-day interpolated + smoothed time series → results/{AOI}_ts_12d_sg_shards/
    8. run_inference_array (or run_inference_slice per index): XGBoost per ts shard
       → results/{AOI}_infer_shards/infer_slice_XXXX_xgb.parquet
    9. merge_inference_to_tif: merge shards to GeoTIFFs
       → results/inference/{AOI}_class_xgb.tif, _prob_xgb.tif

    Prerequisites:
      - S1 pixels dataset at results/s1_pixels_{AOI}_ds/ (from pairs extraction step).
      - Template boundaries/bali_10m_template.tif.
      - For prep_inference DEM: boundaries/surfaceData/dem_to_s1.tif (or BALI_DEM_TIF),
        boundaries/administrative/district.shp (or BALI_SUBPROV_SHP).
    """

    def __init__(self, *, logger: Optional[Any] = None):
        self.logger = logger

    def run(self, *, cfg: RiceMapperRunConfig, steps: List[Dict[str, Any]]) -> Dict[str, Any]:
        base = str(cfg.bali_base_dir)
        env = {"BALI_BASE_DIR": base}
        if cfg.extra_env:
            env.update({k: str(v) for k, v in cfg.extra_env.items()})
        os.environ.update(env)

        def _normalize_aoi_names(raw: Any) -> List[str]:
            if raw is None:
                return []
            if isinstance(raw, (list, tuple, set)):
                return [str(x).strip() for x in raw if str(x).strip()]
            s = str(raw).strip()
            if not s:
                return []
            if s.startswith("[") and s.endswith("]"):
                try:
                    loaded = ast.literal_eval(s)
                    if isinstance(loaded, (list, tuple, set)):
                        out = [str(x).strip() for x in loaded if str(x).strip()]
                        if out:
                            return out
                except Exception:
                    pass
            if "," in s:
                return [x.strip() for x in s.split(",") if x.strip()]
            return [s]

        default_aoi_names = _normalize_aoi_names(cfg.aoi) or _normalize_aoi_names(
            config_store.get_str("BALI_AOI_NAMES", "Tabanan")
        )
        if not default_aoi_names:
            default_aoi_names = ["Tabanan"]
        aoi = default_aoi_names[0]
        paths = RiceMapperPaths(base_dir=base, aoi_names=default_aoi_names)
        selected_data_year = int(config_store.get_int("DATA_YEAR", 2024))

        def _resolve_data_year(step_cfg: Dict[str, Any]) -> int:
            raw = step_cfg.get("data_year", selected_data_year)
            try:
                return int(raw)
            except Exception:
                return int(selected_data_year)

        def _resolve_model_path_for_aoi(step_cfg: Dict[str, Any], p2: RiceMapperPaths, aoi2: str) -> str:
            """
            Resolve model path (keyed first when orchestrator supplies model_key):
            1) step xgb_model_path
            2) cfg.pinned_xgb_model_path (prior rice_training job / disk)
            3) keyed models_v4/xgb_rice_model_{aoi}_{model_key}.joblib
            4) env XGB_MODEL_PATH / BALI_OUT_XGB_MODEL
            5) unkeyed models_v4/xgb_rice_model_{aoi}.joblib
            6) optional any-AOI glob (prefers filename ending with _{model_key}.joblib if set)
            7) auto_train_if_missing (uses cfg.training_signature / cfg.model_key)
            8) legacy results/model/xgb_rice_model.joblib (last resort)
            """
            tried: List[str] = []

            def _hit(p: Path) -> Optional[str]:
                tried.append(str(p))
                return str(p) if p.exists() else None

            sp = step_cfg.get("xgb_model_path")
            if sp and str(sp).strip():
                r = _hit(Path(str(sp).strip()))
                if r:
                    return r

            pin = cfg.pinned_xgb_model_path
            if pin and str(pin).strip():
                r = _hit(Path(str(pin).strip()))
                if r:
                    return r

            mk = str(cfg.model_key).strip() if cfg.model_key else ""
            if mk:
                r = _hit(keyed_model_path(p2.results_dir, p2.aoi_slug, mk))
                if r:
                    return r

            for ev in (
                config_store.get_str("XGB_MODEL_PATH", ""),
                config_store.get_str("BALI_OUT_XGB_MODEL", ""),
            ):
                if ev and str(ev).strip():
                    r = _hit(Path(str(ev).strip()))
                    if r:
                        return r

            r = _hit(p2.results_dir / "models_v4" / f"xgb_rice_model_{p2.aoi_slug}.joblib")
            if r:
                return r

            allow_any_aoi = bool(
                step_cfg.get(
                    "allow_any_aoi_model_fallback",
                    config_store.get_bool("ALLOW_ANY_AOI_MODEL_FALLBACK", False),
                )
            )
            if allow_any_aoi:
                model_dir = p2.results_dir / "models_v4"
                if model_dir.exists():
                    globs = sorted(model_dir.glob("xgb_rice_model_*.joblib"), key=lambda x: x.stat().st_mtime, reverse=True)
                    if mk:
                        suff = f"_{mk}.joblib"
                        pref = [p for p in globs if p.name.endswith(suff)]
                        if pref:
                            if self.logger:
                                self.logger.warning(
                                    f"[rice_mapper_lib] inference: using any-AOI keyed fallback {pref[0].name}"
                                )
                            return str(pref[0])
                    if globs:
                        if self.logger:
                            self.logger.warning(
                                f"[rice_mapper_lib] inference: AOI model missing for {p2.aoi_slug}; "
                                f"using fallback model {globs[0].name}"
                            )
                        return str(globs[0])

            auto_train = bool(
                step_cfg.get(
                    "auto_train_if_missing",
                    config_store.get_bool("AUTO_TRAIN_MODEL_IF_MISSING", True),
                )
            )
            if auto_train:
                if self.logger:
                    self.logger.info(
                        f"[rice_mapper_lib] inference: model missing for AOI={aoi2}; "
                        "running training automatically (auto_train_if_missing=true)."
                    )
                # Safeguard nested auto-train (inside inference worker): keep training bounded by
                # default unless operator explicitly provides env overrides.
                nested_env = dict(cfg.extra_env or {})
                auto_train_max_rows = int(
                    step_cfg.get(
                        "auto_train_max_rows",
                        config_store.get_int("AUTO_TRAIN_MAX_ROWS", 200000),
                    )
                )
                auto_train_s1_cap = int(
                    step_cfg.get(
                        "auto_train_s1_load_row_cap",
                        config_store.get_int("AUTO_TRAIN_S1_LOAD_ROW_CAP", auto_train_max_rows),
                    )
                )
                if auto_train_max_rows > 0 and not str(nested_env.get("TRAIN_MAX_ROWS", "")).strip():
                    nested_env["TRAIN_MAX_ROWS"] = str(auto_train_max_rows)
                if auto_train_s1_cap > 0 and not str(nested_env.get("TRAIN_S1_LOAD_ROW_CAP", "")).strip():
                    nested_env["TRAIN_S1_LOAD_ROW_CAP"] = str(auto_train_s1_cap)
                if self.logger:
                    self.logger.info(
                        "[rice_mapper_lib] inference: auto-train safeguards "
                        f"TRAIN_MAX_ROWS={nested_env.get('TRAIN_MAX_ROWS')} "
                        f"TRAIN_S1_LOAD_ROW_CAP={nested_env.get('TRAIN_S1_LOAD_ROW_CAP')}"
                    )
                tsvc = RiceTrainingService(logger=self.logger)
                tout = tsvc.run(
                    cfg=RiceMapperRunConfig(
                        bali_base_dir=base,
                        aoi=aoi2,
                        extra_env=nested_env,
                        training_signature=cfg.training_signature,
                        model_key=str(cfg.model_key).strip() if cfg.model_key else None,
                    )
                )
                trained_model = Path(str(tout.get("model_path", "")).strip()) if tout else None
                if trained_model and trained_model.exists():
                    return str(trained_model)

            r = _hit(p2.results_dir / "model" / "xgb_rice_model.joblib")
            if r:
                if self.logger:
                    self.logger.warning(
                        "[rice_mapper_lib] inference: using legacy global model "
                        "results/model/xgb_rice_model.joblib (last resort)."
                    )
                return r

            checked = ", ".join(tried[:24]) + ("..." if len(tried) > 24 else "")
            raise FileNotFoundError(
                f"XGBoost model not found for AOI '{p2.aoi_slug}'. Tried (sample): {checked}. "
                "Provide xgb_model_path, run rice_training for this signature, set env model path, "
                "or enable auto_train_if_missing/allow_any_aoi_model_fallback."
            )

        def _ndvi_health(ndvi_path: Path) -> Dict[str, int]:
            out = {
                "rows": 0,
                "bands": 0,
                "finite_any_rows": 0,
                "finite_total": 0,
            }
            if not ndvi_path.exists():
                return out
            try:
                import numpy as np
                import importlib
                pas_ds = importlib.import_module("pyarrow.dataset")

                dset = pas_ds.dataset(str(ndvi_path), format="parquet")
                cols = [c for c in (dset.schema.names or []) if str(c).startswith("ndvi_b")]
                out["bands"] = int(len(cols))
                if not cols:
                    return out
                tab = dset.to_table(columns=cols).to_pandas()
                out["rows"] = int(len(tab))
                if out["rows"] <= 0:
                    return out
                arr = tab.to_numpy(dtype="float32")
                finite = np.isfinite(arr)
                out["finite_total"] = int(finite.sum())
                out["finite_any_rows"] = int(finite.any(axis=1).sum())
            except Exception:
                # Keep stats as zeros so downstream error is explicit and actionable.
                return out
            return out

        def _ensure_ndvi_ready_for_inference(*, p2: RiceMapperPaths, step_cfg: Dict[str, Any]) -> None:
            ndvi_cfg = step_cfg.get("ndvi_parquet")
            ndvi_path = Path(str(ndvi_cfg).strip()) if ndvi_cfg and str(ndvi_cfg).strip() else p2.ndvi_inference_parquet
            stats = _ndvi_health(ndvi_path)
            if stats["finite_any_rows"] > 0:
                return

            auto_rebuild_ndvi = bool(
                step_cfg.get(
                    "auto_rebuild_ndvi_if_invalid",
                    config_store.get_bool("NDVI_PREFLIGHT_AUTO_REBUILD", True),
                )
            )
            if auto_rebuild_ndvi:
                data_year = _resolve_data_year(step_cfg)
                frequency_days = int(
                    step_cfg.get("frequency", config_store.get_int("VALID_VALUES_FREQUENCY", 30))
                )
                if self.logger:
                    self.logger.warning(
                        f"[rice_mapper_lib] ndvi_preflight: invalid NDVI parquet at {ndvi_path}; "
                        "re-running prep_inference with run_ndvi=true before continuing."
                    )
                run_prep_inference(
                    paths=p2,
                    run_dem=False,
                    run_ndvi=True,
                    run_lswi=False,
                    run_ndvi_script=False,
                    run_lswi_script=False,
                    script_base_dir=base,
                    data_year=data_year,
                    frequency_days=frequency_days,
                    logger=self.logger,
                )
                stats = _ndvi_health(ndvi_path)

            if stats["finite_any_rows"] <= 0:
                extra_hint = ""
                if int(stats.get("bands", 0)) <= 1:
                    extra_hint = (
                        " NDVI source appears single-band (bands<=1), so temporal features like NDVI range "
                        "cannot be computed reliably. Ensure Step 2 produced multiple merged/count_valid windows "
                        "(e.g. files_counted>=2 for NDVI) before running inference."
                    )
                raise RuntimeError(
                    "Rice inference preflight failed: NDVI parquet has zero finite NDVI values. "
                    f"path={ndvi_path}, rows={stats['rows']}, bands={stats['bands']}, "
                    f"finite_any_rows={stats['finite_any_rows']}, finite_total={stats['finite_total']}. "
                    f"Aborting early to avoid long run with all-zero classification output.{extra_hint}"
                )

        def _merge_year_step(*, step_cfg: Dict[str, Any]) -> Dict[str, Any]:
            """Merge L30+S30 index rasters per DOY (in-repo equivalent of wri-rs-mapper merger.py)."""
            workdir = str(step_cfg.get("workdir") or base).strip() or base
            year = _resolve_data_year(step_cfg)
            frequency = int(step_cfg.get("frequency", config_store.get_int("VALID_VALUES_FREQUENCY", 30)))
            overlap = bool(step_cfg.get("overlap", False))
            index = str(step_cfg.get("index", "NDVI")).strip()
            outdir = str(
                step_cfg.get("mosaic_outdir")
                or config_store.get_str("RS_MOSAIC_OUTDIR", "mosaic_imageries")
            )
            svc = MergeService(logger=self.logger)
            return svc.merge_year(
                cfg=MergeConfig(
                    workdir=workdir,
                    year=year,
                    frequency=frequency,
                    overlap=overlap,
                    outdir=outdir,
                    index=index,
                )
            )

        def _count_valid_step(*, step_cfg: Dict[str, Any]) -> Dict[str, Any]:
            """Build valid_count / valid_values rasters from merged_* stacks (rs_mapper_lib.count_valid)."""
            workdir = str(step_cfg.get("workdir") or base).strip() or base
            year = _resolve_data_year(step_cfg)
            frequency = int(step_cfg.get("frequency", config_store.get_int("VALID_VALUES_FREQUENCY", 30)))
            overlap = bool(step_cfg.get("overlap", False))
            index = str(step_cfg.get("index", "NDVI")).strip()
            mosaic_outdir = str(
                step_cfg.get("mosaic_outdir")
                or config_store.get_str("RS_MOSAIC_OUTDIR", "mosaic_imageries")
            )
            min_merged = int(step_cfg.get("min_merged_rasters", config_store.get_int("COUNT_VALID_MIN_MERGED", 1)))
            svc = CountValidService(logger=self.logger)
            return svc.run(
                cfg=CountValidConfig(
                    workdir=workdir,
                    year=year,
                    frequency=frequency,
                    overlap=overlap,
                    index=index,
                    mosaic_outdir=mosaic_outdir,
                    min_merged_rasters=min_merged,
                )
            )

        def _create_valid_values_cog_step(*, step_cfg: Dict[str, Any], p2: RiceMapperPaths) -> Dict[str, Any]:
            """
            GDAL COG conversion for stacks produced by wri-rs-mapper runner.sh (merger/count_valid).

            Mirrors wri-rs-mapper-main/create_cog.sh:
              valid_values_<INDEX>_<year>.tif → valid_values_<INDEX>_<year>_COG.tif

            Optionally copies into ndvi/ or lswi/ so prep_ndvi / prep_lswi default paths resolve.
            """
            year = _resolve_data_year(step_cfg)
            frequency = int(step_cfg.get("frequency", config_store.get_int("VALID_VALUES_FREQUENCY", 30)))
            index = str(step_cfg.get("index", "NDVI")).strip()
            overlap = bool(step_cfg.get("overlap", False))
            data_dir = Path(
                str(
                    step_cfg.get("data_dir")
                    or config_store.get_str(
                        "VALID_VALUES_DATA_DIR",
                        str(Path(base) / "mosaic_imageries"),
                    )
                )
            )
            if overlap:
                day_dir = data_dir / "overlap" / f"{frequency * 2}day"
                legacy_day_dir = data_dir / f"overlap_{frequency * 2}day"
            else:
                day_dir = data_dir / f"{frequency}day"
                legacy_day_dir = day_dir
            inp = day_dir / f"valid_values_{index}_{year}.tif"
            if not inp.exists() and legacy_day_dir != day_dir:
                inp = legacy_day_dir / f"valid_values_{index}_{year}.tif"
            out_cog = day_dir / f"valid_values_{index}_{year}_COG.tif"
            skip_if_exists = bool(step_cfg.get("skip_if_exists", True))
            copy_to_prep_dir = bool(step_cfg.get("copy_to_prep_dir", True))

            if skip_if_exists and out_cog.exists():
                msg = f"[rice_mapper_lib] create_valid_values_cog: skip (exists): {out_cog}"
                if self.logger:
                    self.logger.info(msg)
                out: Dict[str, Any] = {"skipped": True, "out_cog": str(out_cog)}
                if copy_to_prep_dir:
                    if index.upper() == "NDVI":
                        dest = p2.ndvi_dir / f"valid_values_NDVI_{year}_COG.tif"
                        if not dest.exists() or dest.stat().st_mtime < out_cog.stat().st_mtime:
                            p2.ndvi_dir.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(out_cog, dest)
                            out["copied_to"] = str(dest)
                    elif index.upper() == "LSWI":
                        dest = p2.lswi_dir / f"valid_values_LSWI_{year}_COG.tif"
                        if not dest.exists() or dest.stat().st_mtime < out_cog.stat().st_mtime:
                            p2.lswi_dir.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(out_cog, dest)
                            out["copied_to"] = str(dest)
                return out

            if not inp.exists():
                raise FileNotFoundError(
                    f"valid_values stack not found: {inp}. "
                    "Run RS merge + count_valid (orchestrator Step 2, or "
                    "python -m app.services.rs_mapper_lib.count_valid), "
                    "or set VALID_VALUES_DATA_DIR / step data_dir to the parent of "
                    f"{frequency}day/valid_values_{index}_{year}.tif (or overlap/{frequency * 2}day for overlap mode)."
                )

            day_dir.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                [
                    "gdal_translate",
                    "-of",
                    "COG",
                    "-co",
                    "COMPRESS=DEFLATE",
                    "-co",
                    "BLOCKSIZE=256",
                    "-co",
                    "NUM_THREADS=4",
                    str(inp),
                    str(out_cog),
                ],
                check=True,
            )
            if self.logger:
                self.logger.info(f"[rice_mapper_lib] create_valid_values_cog: wrote {out_cog}")

            result: Dict[str, Any] = {"inp": str(inp), "out_cog": str(out_cog)}
            if copy_to_prep_dir:
                if index.upper() == "NDVI":
                    dest = p2.ndvi_dir / f"valid_values_NDVI_{year}_COG.tif"
                    p2.ndvi_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(out_cog, dest)
                    result["copied_to"] = str(dest)
                elif index.upper() == "LSWI":
                    dest = p2.lswi_dir / f"valid_values_LSWI_{year}_COG.tif"
                    p2.lswi_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(out_cog, dest)
                    result["copied_to"] = str(dest)
            return result

        executed: List[Dict[str, Any]] = []
        for step in steps or []:
            step_type = str(step.get("type") or step.get("name") or "").strip()
            step_cfg = step.get("config") or {}

            if step_type in ("merge_year", "rs_merge", "merge"):
                result = _merge_year_step(step_cfg=step_cfg)
                written = int(result.get("written", 0))
                if written <= 0:
                    raise RuntimeError(
                        f"merge_year produced no outputs for index={result.get('index')!r} year={result.get('year')!r}. "
                        "Check mosaic/indices steps and S30/L30 *.<INDEX>.tif inputs under <workdir>/S30/<year> and L30/<year>."
                    )
                executed.append({"type": step_type, "ok": True, "result": result})
                continue
            elif step_type in ("count_valid", "rs_count_valid"):
                # Uses <workdir>/<mosaic_outdir>/<frequency>day/merged_<INDEX>_<year>_doy*.tif
                result = _count_valid_step(step_cfg=step_cfg)
                executed.append({"type": step_type, "ok": True, "result": result})
                continue
            elif step_type in ("create_valid_values_cog", "valid_values_cog"):
                aoi_names2 = _normalize_aoi_names(step_cfg.get("aoi")) or default_aoi_names
                p2 = RiceMapperPaths(base_dir=base, aoi_names=aoi_names2)
                result = _create_valid_values_cog_step(step_cfg=step_cfg, p2=p2)
                executed.append({"type": step_type, "ok": True, "result": result})
                continue
            elif step_type == "prep_inference":
                # Prep inference: DEM, NDVI, LSWI (in-process and/or external scripts) for chosen AOI
                aoi_names2 = _normalize_aoi_names(step_cfg.get("aoi")) or default_aoi_names
                aoi2 = aoi_names2[0]
                p2 = RiceMapperPaths(base_dir=base, aoi_names=aoi_names2)
                run_dem = step_cfg.get("run_dem", True)
                run_ndvi = step_cfg.get("run_ndvi", False)
                run_lswi = step_cfg.get("run_lswi", False)
                run_ndvi_script = step_cfg.get("run_ndvi_script", False)
                run_lswi_script = step_cfg.get("run_lswi_script", False)
                script_base = step_cfg.get("script_base_dir") or base
                data_year = _resolve_data_year(step_cfg)
                frequency_days = int(
                    step_cfg.get("frequency", config_store.get_int("VALID_VALUES_FREQUENCY", 30))
                )
                optical_source = step_cfg.get("optical_source") or config_store.get_str("OPTICAL_SOURCE", "auto")
                result = run_prep_inference(
                    paths=p2,
                    run_dem=run_dem,
                    run_ndvi=run_ndvi,
                    run_lswi=run_lswi,
                    run_ndvi_script=run_ndvi_script,
                    run_lswi_script=run_lswi_script,
                    script_base_dir=script_base,
                    data_year=data_year,
                    frequency_days=frequency_days,
                    optical_source=optical_source,
                    ndvi_tif=step_cfg.get("ndvi_tif"),
                    lswi_tif=step_cfg.get("lswi_tif"),
                    logger=self.logger,
                )
                executed.append({"type": step_type, "ok": True, "result": result})
                continue
            elif step_type == "prepare_pairs":
                # Equivalent to submit_index.sh -> prepare_pairs.py
                aoi_names2 = _normalize_aoi_names(step_cfg.get("aoi")) or default_aoi_names
                p2 = RiceMapperPaths(base_dir=base, aoi_names=aoi_names2)
                result = prepare_pairs(
                    cfg=PreparePairsConfig(
                        paths=p2,
                        s1_dir=step_cfg.get("s1_dir"),
                        vv_dir=step_cfg.get("vv_dir"),
                        vh_dir=step_cfg.get("vh_dir"),
                        out_pairs_csv=step_cfg.get("pairs_csv"),
                        skip_if_exists=bool(step_cfg.get("skip_if_exists", True)),
                    ),
                    logger=self.logger,
                )
                res_ok = bool(int(result.get("rows", 0)) > 0)
                executed.append({"type": step_type, "ok": res_ok, "result": result})
                if not res_ok:
                    raise RuntimeError(f"Rice inference step failed: {step_type}")
                continue
            elif step_type in ("reproject_s1", "reproject_s1_to_template"):
                aoi_names2 = _normalize_aoi_names(step_cfg.get("aoi")) or default_aoi_names
                p2 = RiceMapperPaths(base_dir=base, aoi_names=aoi_names2)
                _dy_opt = _resolve_data_year(step_cfg)
                result = reproject_s1_to_template(
                    cfg=ReprojectS1Config(
                        paths=p2,
                        in_dir=step_cfg.get("in_dir"),
                        out_dir=step_cfg.get("out_dir"),
                        template_tif=step_cfg.get("template_tif"),
                        src_nodata=float(step_cfg.get("src_nodata", -9999.0)),
                        dst_nodata=float(step_cfg.get("dst_nodata", -9999.0)),
                        resampling=str(step_cfg.get("resampling", "bilinear")),
                        data_year=_dy_opt,
                    ),
                    logger=self.logger,
                )
                executed.append({"type": step_type, "ok": True, "result": result})
                continue
            elif step_type in ("extract_vv_vh", "extract_vv_vh_regrid"):
                aoi_names2 = _normalize_aoi_names(step_cfg.get("aoi")) or default_aoi_names
                p2 = RiceMapperPaths(base_dir=base, aoi_names=aoi_names2)
                _dy2_opt = _resolve_data_year(step_cfg)
                result = extract_vv_vh_regrid(
                    cfg=ExtractVVVHConfig(
                        paths=p2,
                        in_dir=step_cfg.get("in_dir"),
                        out_vv_dir=step_cfg.get("vv_dir"),
                        out_vh_dir=step_cfg.get("vh_dir"),
                        nodata=float(step_cfg.get("nodata", -9999.0)),
                        data_year=_dy2_opt,
                    ),
                    logger=self.logger,
                )
                executed.append({"type": step_type, "ok": True, "result": result})
                continue
            elif step_type == "run_pairs":
                # Equivalent to scripts/run_pairs.sh: run all pairs from pairs_index.csv
                aoi_names2 = _normalize_aoi_names(step_cfg.get("aoi")) or default_aoi_names
                p2 = RiceMapperPaths(base_dir=base, aoi_names=aoi_names2)
                aoi_names = _normalize_aoi_names(step_cfg.get("aoi_names")) or aoi_names2
                pairs_csv = step_cfg.get("pairs_csv")
                result = run_pairs_from_index_csv(
                    paths=p2,
                    aoi_names=aoi_names,
                    pairs_csv=pairs_csv,
                    skip_if_exists=bool(step_cfg.get("skip_if_exists", True)),
                    logger=self.logger,
                )
                res_ok = bool(int(result.get("processed", 0)) >= 0)
                executed.append({"type": step_type, "ok": res_ok, "result": result})
                if not res_ok:
                    raise RuntimeError(f"Rice inference step failed: {step_type}")
                continue
            elif step_type == "build_id_slices":
                # Build ID slices: prerequisite step that creates slice_XXXX.parquet files
                aoi_names2 = _normalize_aoi_names(step_cfg.get("aoi")) or default_aoi_names
                p2 = RiceMapperPaths(base_dir=base, aoi_names=aoi_names2)
                num_slices = int(step_cfg.get("num_slices", 90))
                result = build_id_slices(
                    paths=p2,
                    num_slices=num_slices,
                    skip_if_exists=bool(step_cfg.get("skip_if_exists", True)),
                    logger=self.logger
                )
                res_ok = bool(result.get("slices_created", 0) > 0)
                executed.append({"type": step_type, "ok": res_ok, "result": result})
                if not res_ok:
                    raise RuntimeError(f"Rice inference step failed: {step_type} - no slices created")
                continue
            elif step_type == "timeseries":
                idx = int(step_cfg.get("index", 0))
                aoi_names2 = _normalize_aoi_names(step_cfg.get("aoi")) or default_aoi_names
                p2 = RiceMapperPaths(base_dir=base, aoi_names=aoi_names2)
                _ensure_ndvi_ready_for_inference(p2=p2, step_cfg=step_cfg)
                outp = run_timeseries_slice(paths=p2, slice_idx=idx, logger=self.logger)
                res_ok = True if outp else True
            elif step_type == "run_timeseries_array":
                # Reference-style "ts_array.sh": run many run_timeseries_slice tasks.
                aoi_names2 = _normalize_aoi_names(step_cfg.get("aoi")) or default_aoi_names
                p2 = RiceMapperPaths(base_dir=base, aoi_names=aoi_names2)
                _ensure_ndvi_ready_for_inference(p2=p2, step_cfg=step_cfg)

                idx_list = step_cfg.get("indices")
                if idx_list and isinstance(idx_list, list):
                    indices = [int(x) for x in idx_list]
                else:
                    num_slices = int(step_cfg.get("num_slices", 0))
                    if num_slices > 0:
                        indices = list(range(num_slices))
                    else:
                        id_dir = Path(step_cfg.get("id_slices_dir") or (p2.results_dir / f"id_slices_{p2.aoi_slug}"))
                        if id_dir.exists():
                            indices = []
                            for p in sorted(id_dir.glob("slice_*.parquet")):
                                m = re.search(r"slice_(\d{4})\.parquet$", p.name)
                                if m:
                                    indices.append(int(m.group(1)))
                        else:
                            indices = []

                cpu_count = os.cpu_count() or 2
                # Conservative default for stability on long-running RQ workers.
                # Operators can still raise via BALI_TS_MAX_WORKERS / step config max_workers.
                ts_default_workers = 1
                ts_workers = int(
                    step_cfg.get(
                        "max_workers",
                        config_store.get_int("BALI_TS_MAX_WORKERS", ts_default_workers),
                    )
                )
                ts_workers = max(1, min(ts_workers, max(1, len(indices))))
                ts_force_serial = bool(
                    step_cfg.get(
                        "force_serial",
                        config_store.get_bool("BALI_TS_FORCE_SERIAL", False),
                    )
                )
                if ts_force_serial:
                    ts_workers = 1

                # Skip already-generated shards before scheduling compute.
                ts_dir = Path(step_cfg.get("out_shards_dir") or (p2.results_dir / f"{p2.aoi_slug}_ts_12d_sg_shards"))
                pending_indices: List[int] = []
                outputs: List[str] = []
                for idx in indices:
                    outp = ts_dir / f"ts_slice_{int(idx):04d}.parquet"
                    if outp.exists():
                        outputs.append(str(outp))
                    else:
                        pending_indices.append(int(idx))
                ts_existing_before = len(outputs)

                ts_group_workers_cfg = step_cfg.get("group_workers")
                if ts_group_workers_cfg is not None:
                    ts_group_workers = int(ts_group_workers_cfg)
                else:
                    ts_group_workers = 1

                if pending_indices:
                    self.logger.info(
                        f"[rice_mapper_lib] run_timeseries_array: pending={len(pending_indices)} "
                        f"existing={len(outputs)} max_workers={ts_workers} "
                        f"group_workers={ts_group_workers} force_serial={ts_force_serial}"
                    )
                    ts_slice_timeout_s = int(
                        step_cfg.get(
                            "slice_timeout_seconds",
                            config_store.get_int("BALI_TS_SLICE_TIMEOUT_SECONDS", 10800),
                        )
                    )
                    ts_slice_timeout_grace_s = int(
                        step_cfg.get(
                            "slice_timeout_grace_seconds",
                            config_store.get_int("BALI_TS_SLICE_TIMEOUT_GRACE_SECONDS", 3600),
                        )
                    )
                    ts_poll_s = int(
                        step_cfg.get(
                            "slice_poll_seconds",
                            config_store.get_int("BALI_TS_SLICE_POLL_SECONDS", 30),
                        )
                    )
                    ts_poll_s = max(5, ts_poll_s)
                    if ts_workers <= 1:
                        for pos, idx in enumerate(pending_indices, start=1):
                            started = float(time.time())
                            self.logger.info(
                                f"[rice_mapper_lib] run_timeseries_array: serial slice start "
                                f"{pos}/{len(pending_indices)} idx={int(idx):04d}"
                            )
                            try:
                                outp = run_timeseries_slice(
                                    paths=p2,
                                    slice_idx=int(idx),
                                    group_workers=(None if ts_group_workers <= 0 else ts_group_workers),
                                    logger=self.logger,
                                )
                                if outp:
                                    outputs.append(str(outp))
                            except Exception as e:
                                raise RuntimeError(
                                    f"Rice inference step failed: run_timeseries_array at slice {idx}: {e}"
                                ) from e
                            elapsed = int(float(time.time()) - started)
                            if elapsed > ts_slice_timeout_s:
                                self.logger.warning(
                                    "[rice_mapper_lib] run_timeseries_array: serial slice exceeded timeout "
                                    f"idx={int(idx):04d} elapsed={elapsed}s "
                                    f"(slice_timeout_seconds={ts_slice_timeout_s})"
                                )
                    else:
                        with ThreadPoolExecutor(max_workers=ts_workers) as ex:
                            fut_to_idx = {
                                ex.submit(
                                    run_timeseries_slice,
                                    paths=p2,
                                    slice_idx=int(idx),
                                    group_workers=(None if ts_group_workers <= 0 else ts_group_workers),
                                    logger=self.logger,
                                ): int(idx)
                                for idx in pending_indices
                            }
                            fut_started = {f: float(time.time()) for f in fut_to_idx}
                            fut_warned_soft_timeout = set()
                            pending_futs = set(fut_to_idx.keys())
                            while pending_futs:
                                done, pending_futs = wait(
                                    pending_futs, timeout=ts_poll_s, return_when=FIRST_COMPLETED
                                )
                                for fut in done:
                                    idx = fut_to_idx[fut]
                                    try:
                                        outp = fut.result()
                                        if outp:
                                            outputs.append(str(outp))
                                    except Exception as e:
                                        raise RuntimeError(
                                            f"Rice inference step failed: run_timeseries_array at slice {idx}: {e}"
                                        ) from e
                                now = float(time.time())
                                for fut in list(pending_futs):
                                    idx = fut_to_idx[fut]
                                    elapsed = int(now - fut_started.get(fut, now))
                                    outp = ts_dir / f"ts_slice_{int(idx):04d}.parquet"

                                    # If output is already materialized on disk, allow the future to finish naturally.
                                    # This avoids false timeout failures caused by delayed future completion/collection.
                                    if outp.exists():
                                        continue

                                    if elapsed > ts_slice_timeout_s and fut not in fut_warned_soft_timeout:
                                        self.logger.warning(
                                            "[rice_mapper_lib] run_timeseries_array: soft timeout reached at "
                                            f"slice={int(idx):04d} elapsed={elapsed}s "
                                            f"(slice_timeout_seconds={ts_slice_timeout_s}, "
                                            f"grace_seconds={ts_slice_timeout_grace_s}). "
                                            "Allowing grace period before hard-fail."
                                        )
                                        fut_warned_soft_timeout.add(fut)

                                    if elapsed > (ts_slice_timeout_s + ts_slice_timeout_grace_s):
                                        raise RuntimeError(
                                            "Rice inference step failed: run_timeseries_array timeout at "
                                            f"slice {idx} after {elapsed}s "
                                            f"(slice_timeout_seconds={ts_slice_timeout_s}, "
                                            f"slice_timeout_grace_seconds={ts_slice_timeout_grace_s}). "
                                            "Tune BALI_TS_MAX_WORKERS/BALI_TS_SLICE_TIMEOUT_SECONDS or "
                                            "reduce group_workers for heavy slices."
                                        )
                # Disk truth vs expected indices (helps diagnose “only a few ts_slice_*.parquet” folders).
                missing_ts: List[int] = []
                for idx in indices:
                    if not (ts_dir / f"ts_slice_{int(idx):04d}.parquet").exists():
                        missing_ts.append(int(idx))
                self.logger.info(
                    f"[rice_mapper_lib] run_timeseries_array: summary AOI={p2.aoi_slug} "
                    f"dir={ts_dir} expected_indices={len(indices)} "
                    f"existing_before_run={ts_existing_before} pending_ran={len(pending_indices)} "
                    f"outputs_tracked={len(outputs)} on_disk={len(indices) - len(missing_ts)}"
                )
                if missing_ts:
                    self.logger.warning(
                        f"[rice_mapper_lib] run_timeseries_array: missing {len(missing_ts)} ts_slice parquet(s); "
                        f"first_missing={missing_ts[:25]}{'...' if len(missing_ts) > 25 else ''}"
                    )
                res_ok = len(outputs) >= 0
                executed.append(
                    {
                        "type": step_type,
                        "ok": res_ok,
                        "result": {
                            "indices": indices,
                            "pending_indices": pending_indices,
                            "outputs": outputs,
                            "max_workers": ts_workers,
                            "group_workers": ts_group_workers,
                        },
                    }
                )
                if not res_ok:
                    raise RuntimeError(f"Rice inference step failed: {step_type}")
                continue
            elif step_type in ("run_inference_slice", "inference"):
                # Explicit reference-style naming: run_inference_slice.py --index <slice>
                idx = int(step_cfg.get("index", step_cfg.get("slice_id", 0)))
                aoi_names2 = _normalize_aoi_names(step_cfg.get("aoi")) or default_aoi_names
                aoi2 = aoi_names2[0]
                p2 = RiceMapperPaths(base_dir=base, aoi_names=aoi_names2)
                _ensure_ndvi_ready_for_inference(p2=p2, step_cfg=step_cfg)
                model_path = _resolve_model_path_for_aoi(step_cfg, p2, aoi2)
                outp = run_inference_slice(
                    paths=p2,
                    slice_id=idx,
                    template_tif=step_cfg.get("template_tif"),
                    ts_shards_dir=step_cfg.get("ts_shards_dir"),
                    out_dir=step_cfg.get("out_dir"),
                    xgb_model_path=model_path,
                    dem_parquet=step_cfg.get("dem_parquet"),
                    ndvi_parquet=step_cfg.get("ndvi_parquet"),
                    lswi_parquet=step_cfg.get("lswi_parquet"),
                    regency_shp=step_cfg.get("regency_shp"),
                    regency_field=str(step_cfg.get("regency_field", "district")),
                    district_shp=step_cfg.get("district_shp"),
                    district_field=str(step_cfg.get("district_field", "village")),
                    district_rice_json=step_cfg.get("district_rice_json"),
                    district_shp_ind3=step_cfg.get("district_shp_ind3"),
                    district_field_ind3=str(step_cfg.get("district_field_ind3", "subdist")),
                    district_rice_json_ind3=step_cfg.get("district_rice_json_ind3"),
                    keep_only_direction=step_cfg.get("keep_only_direction"),
                    data_year=_resolve_data_year(step_cfg),
                    logger=self.logger,
                )
                res_ok = True if outp else False
            elif step_type == "run_inference_array":
                # Reference: scripts/run_inference_array.sh / slurm/submit_inference_array.sh spawn
                # one run_inference_slice.py per slice id. Here: ThreadPoolExecutor ×
                # models.inference_slice.run_inference_slice (same math as the reference script).
                aoi_names2 = _normalize_aoi_names(step_cfg.get("aoi")) or default_aoi_names
                aoi2 = aoi_names2[0]
                p2 = RiceMapperPaths(base_dir=base, aoi_names=aoi_names2)
                _ensure_ndvi_ready_for_inference(p2=p2, step_cfg=step_cfg)

                # Determine indices to run (priority: explicit -> num_slices -> detect ts shards)
                idx_list = step_cfg.get("indices")
                if idx_list and isinstance(idx_list, list):
                    indices = [int(x) for x in idx_list]
                else:
                    num_slices = int(step_cfg.get("num_slices", 0))
                    if num_slices > 0:
                        indices = list(range(num_slices))
                    else:
                        ts_dir = Path(step_cfg.get("ts_shards_dir") or (p2.results_dir / f"{p2.aoi_slug}_ts_12d_sg_shards"))
                        if ts_dir.exists():
                            indices = []
                            for p in sorted(ts_dir.glob("ts_slice_*.parquet")):
                                m = re.search(r"ts_slice_(\d{4})\.parquet$", p.name)
                                if m:
                                    indices.append(int(m.group(1)))
                        else:
                            indices = []

                model_path = _resolve_model_path_for_aoi(step_cfg, p2, aoi2)
                cpu_count = os.cpu_count() or 2
                # Default to full host cores (bounded by pending slice count below).
                infer_default_workers = max(1, int(cpu_count))
                infer_workers = int(
                    step_cfg.get(
                        "max_workers",
                        config_store.get_int("BALI_INFER_MAX_WORKERS", infer_default_workers),
                    )
                )
                infer_workers = max(1, min(infer_workers, max(1, len(indices))))

                infer_dir = Path(step_cfg.get("out_dir") or (p2.results_dir / f"{p2.aoi_slug}_infer_shards"))
                ts_dir_resolved = Path(
                    step_cfg.get("ts_shards_dir") or (p2.results_dir / f"{p2.aoi_slug}_ts_12d_sg_shards")
                )
                pending_indices: List[int] = []
                outputs: List[str] = []
                for idx in indices:
                    outp = infer_dir / f"infer_slice_{int(idx):04d}_xgb.parquet"
                    if outp.exists():
                        outputs.append(str(outp))
                    else:
                        pending_indices.append(int(idx))

                infer_slice_threads_cfg = step_cfg.get("slice_cpu_threads")
                if infer_slice_threads_cfg is not None:
                    infer_slice_threads = int(infer_slice_threads_cfg)
                else:
                    infer_slice_threads = 1 if infer_workers > 1 else 0
                infer_model_n_jobs_cfg = step_cfg.get("model_n_jobs")
                if infer_model_n_jobs_cfg is not None:
                    infer_model_n_jobs = int(infer_model_n_jobs_cfg)
                else:
                    infer_model_n_jobs = 1 if infer_workers > 1 else 0

                if pending_indices:
                    self.logger.info(
                        f"[rice_mapper_lib] run_inference_array: pending={len(pending_indices)} "
                        f"existing={len(outputs)} max_workers={infer_workers} "
                        f"slice_cpu_threads={infer_slice_threads} model_n_jobs={infer_model_n_jobs}"
                    )
                    self.logger.info(
                        f"[rice_mapper_lib] run_inference_array: ts_dir={ts_dir_resolved} out_dir={infer_dir}"
                    )
                    with ThreadPoolExecutor(max_workers=infer_workers) as ex:
                        fut_to_idx = {
                            ex.submit(
                                run_inference_slice,
                                paths=p2,
                                slice_id=int(idx),
                                template_tif=step_cfg.get("template_tif"),
                                ts_shards_dir=step_cfg.get("ts_shards_dir"),
                                out_dir=step_cfg.get("out_dir"),
                                xgb_model_path=model_path,
                                dem_parquet=step_cfg.get("dem_parquet"),
                                ndvi_parquet=step_cfg.get("ndvi_parquet"),
                                lswi_parquet=step_cfg.get("lswi_parquet"),
                                regency_shp=step_cfg.get("regency_shp"),
                                regency_field=str(step_cfg.get("regency_field", "district")),
                                district_shp=step_cfg.get("district_shp"),
                                district_field=str(step_cfg.get("district_field", "village")),
                                district_rice_json=step_cfg.get("district_rice_json"),
                                district_shp_ind3=step_cfg.get("district_shp_ind3"),
                                district_field_ind3=str(step_cfg.get("district_field_ind3", "subdist")),
                                district_rice_json_ind3=step_cfg.get("district_rice_json_ind3"),
                                keep_only_direction=step_cfg.get("keep_only_direction"),
                                data_year=_resolve_data_year(step_cfg),
                                skip_if_exists=bool(step_cfg.get("skip_if_exists", True)),
                                cpu_threads=(None if infer_slice_threads <= 0 else infer_slice_threads),
                                model_n_jobs=(None if infer_model_n_jobs <= 0 else infer_model_n_jobs),
                                logger=self.logger,
                            ): int(idx)
                            for idx in pending_indices
                        }
                        for fut in as_completed(fut_to_idx):
                            idx = fut_to_idx[fut]
                            try:
                                outp = fut.result()
                                if outp:
                                    outputs.append(str(outp))
                                    self.logger.info(
                                        f"[rice_mapper_lib] run_inference_array: completed slice={int(idx):04d} "
                                        f"out={outp}"
                                    )
                            except Exception as e:
                                raise RuntimeError(
                                    f"Rice inference step failed: run_inference_array at slice {idx}: {e}"
                                ) from e
                res_ok = len(outputs) >= 0
                executed.append(
                    {
                        "type": step_type,
                        "ok": res_ok,
                        "result": {
                            "indices": indices,
                            "pending_indices": pending_indices,
                            "outputs": outputs,
                            "max_workers": infer_workers,
                            "slice_cpu_threads": infer_slice_threads,
                            "model_n_jobs": infer_model_n_jobs,
                        },
                    }
                )
                if not res_ok:
                    raise RuntimeError(f"Rice inference step failed: {step_type}")
                continue
            elif step_type in ("merge_inference_to_tif", "merge"):
                aoi_names2 = _normalize_aoi_names(step_cfg.get("aoi")) or default_aoi_names
                p2 = RiceMapperPaths(base_dir=base, aoi_names=aoi_names2)
                outs = merge_inference_to_tif(
                    paths=p2,
                    variant_tag=str(step_cfg.get("variant_tag", "xgb")),
                    infer_dir=step_cfg.get("infer_dir"),
                    template_tif=step_cfg.get("template_tif"),
                    out_dir=step_cfg.get("out_dir"),
                    logger=self.logger,
                )
                res_ok = True if outs else False
            elif step_type in ("phenology_classification", "rice_phenology"):
                aoi_names2 = _normalize_aoi_names(step_cfg.get("aoi")) or default_aoi_names
                p2 = RiceMapperPaths(base_dir=base, aoi_names=aoi_names2)

                step3_rice_extent_tif = Path(
                    str(
                        step_cfg.get("step3_rice_extent_tif")
                        or step_cfg.get("STEP3_RICE_EXTENT_TIF")
                        or (p2.inference_out_dir / f"{p2.aoi_slug}_class_xgb.tif")
                    )
                )
                out_dir = Path(
                    str(
                        step_cfg.get("out_dir")
                        or step_cfg.get("OUT_DIR")
                        or (p2.results_dir / "phenology")
                    )
                )
                s1_ts_shards_dir = Path(
                    str(
                        step_cfg.get("s1_ts_shards_dir")
                        or step_cfg.get("S1_TS_SHARDS_DIR")
                        or p2.ts_shards_dir
                    )
                )
                s2_ndvi_parquet = Path(
                    str(
                        step_cfg.get("s2_ndvi_parquet")
                        or step_cfg.get("S2_NDVI_PARQUET")
                        or p2.ndvi_inference_parquet
                    )
                )
                s2_lswi_parquet = Path(
                    str(
                        step_cfg.get("s2_lswi_parquet")
                        or step_cfg.get("S2_LSWI_PARQUET")
                        or p2.lswi_inference_parquet
                    )
                )
                thresholds_raw = step_cfg.get("thresholds")
                thresholds_map = thresholds_raw if isinstance(thresholds_raw, dict) else {}
                thresholds = PhenologyThresholds(
                    flooded_ndvi_last_max=float(
                        thresholds_map.get(
                            "flooded_ndvi_last_max",
                            step_cfg.get("flooded_ndvi_last_max", 0.40),
                        )
                    ),
                    flooded_lswi_last_min=float(
                        thresholds_map.get(
                            "flooded_lswi_last_min",
                            step_cfg.get("flooded_lswi_last_min", 0.10),
                        )
                    ),
                    flooded_vh_last_max=float(
                        thresholds_map.get(
                            "flooded_vh_last_max",
                            step_cfg.get("flooded_vh_last_max", -15.0),
                        )
                    ),
                    vegetative_ndvi_last_min=float(
                        thresholds_map.get(
                            "vegetative_ndvi_last_min",
                            step_cfg.get("vegetative_ndvi_last_min", 0.40),
                        )
                    ),
                    vegetative_ndvi_last_max=float(
                        thresholds_map.get(
                            "vegetative_ndvi_last_max",
                            step_cfg.get("vegetative_ndvi_last_max", 0.72),
                        )
                    ),
                    vegetative_ndvi_amp_min=float(
                        thresholds_map.get(
                            "vegetative_ndvi_amp_min",
                            step_cfg.get("vegetative_ndvi_amp_min", 0.12),
                        )
                    ),
                    vegetative_vh_amp_min=float(
                        thresholds_map.get(
                            "vegetative_vh_amp_min",
                            step_cfg.get("vegetative_vh_amp_min", 0.90),
                        )
                    ),
                    generative_ndvi_max_min=float(
                        thresholds_map.get(
                            "generative_ndvi_max_min",
                            step_cfg.get("generative_ndvi_max_min", 0.72),
                        )
                    ),
                    generative_ndvi_last_min=float(
                        thresholds_map.get(
                            "generative_ndvi_last_min",
                            step_cfg.get("generative_ndvi_last_min", 0.62),
                        )
                    ),
                    generative_lswi_mean_min=float(
                        thresholds_map.get(
                            "generative_lswi_mean_min",
                            step_cfg.get("generative_lswi_mean_min", 0.00),
                        )
                    ),
                    generative_vh_last_min=float(
                        thresholds_map.get(
                            "generative_vh_last_min",
                            step_cfg.get("generative_vh_last_min", -13.5),
                        )
                    ),
                    harvest_ndvi_max_min=float(
                        thresholds_map.get(
                            "harvest_ndvi_max_min",
                            step_cfg.get("harvest_ndvi_max_min", 0.65),
                        )
                    ),
                    harvest_ndvi_last_max=float(
                        thresholds_map.get(
                            "harvest_ndvi_last_max",
                            step_cfg.get("harvest_ndvi_last_max", 0.55),
                        )
                    ),
                    harvest_ndvi_amp_min=float(
                        thresholds_map.get(
                            "harvest_ndvi_amp_min",
                            step_cfg.get("harvest_ndvi_amp_min", 0.18),
                        )
                    ),
                    harvest_vvvh_last_min=float(
                        thresholds_map.get(
                            "harvest_vvvh_last_min",
                            step_cfg.get("harvest_vvvh_last_min", 3.0),
                        )
                    ),
                    harvest_vvvh_amp_min=float(
                        thresholds_map.get(
                            "harvest_vvvh_amp_min",
                            step_cfg.get("harvest_vvvh_amp_min", 0.8),
                        )
                    ),
                    harvest_vh_drop_min=float(
                        thresholds_map.get(
                            "harvest_vh_drop_min",
                            step_cfg.get("harvest_vh_drop_min", 0.8),
                        )
                    ),
                    fallow_ndvi_last_max=float(
                        thresholds_map.get(
                            "fallow_ndvi_last_max",
                            step_cfg.get("fallow_ndvi_last_max", 0.35),
                        )
                    ),
                    fallow_lswi_last_max=float(
                        thresholds_map.get(
                            "fallow_lswi_last_max",
                            step_cfg.get("fallow_lswi_last_max", 0.05),
                        )
                    ),
                    fallow_vh_last_max=float(
                        thresholds_map.get(
                            "fallow_vh_last_max",
                            step_cfg.get("fallow_vh_last_max", -14.5),
                        )
                    ),
                    fallow_vvvh_last_max=float(
                        thresholds_map.get(
                            "fallow_vvvh_last_max",
                            step_cfg.get("fallow_vvvh_last_max", 2.2),
                        )
                    ),
                )
                from .models.optical_source import resolve_optical_stack_paths

                phenology_data_year = int(
                    step_cfg.get("data_year")
                    or step_cfg.get("rs_year")
                    or config_store.get_int("DATA_YEAR", 2024)
                )
                hls_merge_frequency = int(
                    step_cfg.get("hls_merge_frequency")
                    or step_cfg.get("frequency")
                    or config_store.get_int("VALID_VALUES_FREQUENCY", 30)
                )
                hls_merged_dir_cfg = step_cfg.get("hls_merged_dir") or step_cfg.get("HLS_MERGED_DIR")
                if hls_merged_dir_cfg:
                    merged_raw = os.path.expandvars(os.path.expanduser(str(hls_merged_dir_cfg).strip()))
                    merged_raw = merged_raw.replace("${BALI_BASE_DIR}", base).replace("$BALI_BASE_DIR", base)
                    hls_merged_dir = Path(merged_raw)
                else:
                    hls_merged_dir = p2.hls_merged_dir(
                        year=phenology_data_year,
                        frequency_days=hls_merge_frequency,
                    )
                ndvi_cog_cfg = step_cfg.get("ndvi_cog_path") or step_cfg.get("NDVI_COG_PATH")
                optical_source = step_cfg.get("optical_source") or config_store.get_str("OPTICAL_SOURCE", "auto")
                ndvi_stack, lswi_stack, sensor_label = resolve_optical_stack_paths(
                    p2, year=phenology_data_year, optical_source=optical_source
                )
                ndvi_cog_path = Path(str(ndvi_cog_cfg)) if ndvi_cog_cfg else ndvi_stack
                s2_scenes_dir = Path(
                    str(step_cfg.get("s2_scenes_dir") or p2.s2_scenes_dir(phenology_data_year))
                )
                if self.logger:
                    self.logger.info(
                        "[rice_mapper_lib] phenology: optical_source=%s sensor=%s hls_merged_dir=%s s2_scenes=%s",
                        optical_source,
                        sensor_label,
                        hls_merged_dir,
                        s2_scenes_dir,
                    )
                result = run_phenology_classification(
                    step3_rice_extent_tif=step3_rice_extent_tif,
                    s1_ts_shards_dir=s1_ts_shards_dir,
                    s2_ndvi_parquet=s2_ndvi_parquet,
                    s2_lswi_parquet=s2_lswi_parquet,
                    out_dir=out_dir,
                    aoi_slug=p2.aoi_slug,
                    composite_days=int(step_cfg.get("composite_days", 30)),
                    composite_agg=str(step_cfg.get("composite_agg", "median")),
                    thresholds=thresholds,
                    template_tif=step_cfg.get("template_tif") or p2.template_tif,
                    pairs_index_csv=step_cfg.get("pairs_index_csv") or p2.pairs_index_csv,
                    hls_merged_dir=hls_merged_dir,
                    ndvi_cog_path=ndvi_cog_path,
                    data_year=phenology_data_year,
                    optical_source=optical_source,
                    s2_scenes_dir=s2_scenes_dir,
                    use_xgboost=bool(step_cfg.get("use_xgboost", True)),
                    retrain_xgb=bool(step_cfg.get("retrain_xgb", False)),
                    logger=self.logger,
                )
                executed.append({"type": step_type, "ok": True, "result": result})
                continue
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
        for item in executed:
            if not isinstance(item, dict):
                continue
            result = item.get("result")
            if not isinstance(result, dict):
                continue
            for key in (
                "out_phenology_tif",
                "out_combined_rule_tif",
                "out_combined_rule_hybrid_tif",
                "out_phenology_profiles",
                "out_classification",
                "out_timeseries_gpkg",
                "out_image_provenance",
                "out_observation_provenance",
                "out_temporal_features",
            ):
                p = result.get(key)
                if p and str(p) not in outputs:
                    outputs.append(str(p))

        return {"ok": True, "executed": executed, "outputs": outputs}


def generate_inference_steps_for_all_slices(
    *,
    aoi: str,
    num_slices: int = 90,
    include_merge_year: bool = False,
    include_create_valid_values_cog: bool = False,
    include_valid_values_lswi_cog: bool = False,
    include_prep_inference: bool = False,
    include_s1_preprocess: bool = True,
    include_prepare_pairs: bool = False,
    include_run_pairs: bool = False,
    include_build_id_slices: bool = True,
) -> List[Dict[str, Any]]:
    """
    Helper function to generate inference steps for all slices.

    This is useful when you want to process all slices (0 to num_slices-1).
    Inference is one ``run_inference_array`` step (parallel in-process), matching
    the reference repo’s per-slice ``run_inference_slice.py`` jobs.

    Args:
        aoi: AOI name (e.g., "Tabanan", "Gianyar")
        num_slices: Number of slices to process (default: 90)
        include_merge_year: If True (with include_create_valid_values_cog), prepend merge_year per index
            so merged_* rasters exist (MergeService ≈ reference merger.py). Otherwise count_valid
            verifies merged files exist and fails fast with an actionable error.
        include_create_valid_values_cog: If True, prepend count_valid then GDAL COG for NDVI
            (in-repo: mosaic_imageries → valid_values_*.tif → *_COG.tif; mirrors reference
            count_valid.py + create_cog.sh). Requires merged_<INDEX>_<year>_doy*.tif unless include_merge_year.
        include_valid_values_lswi_cog: If True (with include_create_valid_values_cog), also
            convert valid_values_LSWI_<year>.tif — omit unless that stack exists.
        include_prep_inference: If True, prepend prep_inference (DEM + optional NDVI/LSWI)
        include_s1_preprocess: Whether to include S1 reproject + VV/VH extract steps (default: True)
        include_prepare_pairs: Whether to include prepare_pairs step after prep (default: False)
        include_run_pairs: Whether to include run_pairs step after prepare_pairs (default: False)
        include_build_id_slices: Whether to include build_id_slices step (default: True)

    Returns:
        List of step dictionaries ready to pass to RiceInferenceService.run()

    Example:
        steps = generate_inference_steps_for_all_slices(aoi="Tabanan", num_slices=90, include_prep_inference=True)
        svc = RiceInferenceService(logger=logger)
        svc.run(cfg=cfg, steps=steps)
    """
    steps: List[Dict[str, Any]] = []

    if include_create_valid_values_cog:
        if include_merge_year:
            steps.append({
                "name": "merge_year_ndvi",
                "type": "merge_year",
                "config": {"aoi": aoi, "index": "NDVI"},
            })
        steps.append({
            "name": "count_valid_ndvi",
            "type": "count_valid",
            "config": {"aoi": aoi, "index": "NDVI"},
        })
        steps.append({
            "name": "create_valid_values_cog_ndvi",
            "type": "create_valid_values_cog",
            "config": {"aoi": aoi, "index": "NDVI"},
        })
        if include_valid_values_lswi_cog:
            if include_merge_year:
                steps.append({
                    "name": "merge_year_lswi",
                    "type": "merge_year",
                    "config": {"aoi": aoi, "index": "LSWI"},
                })
            steps.append({
                "name": "count_valid_lswi",
                "type": "count_valid",
                "config": {"aoi": aoi, "index": "LSWI"},
            })
            steps.append({
                "name": "create_valid_values_cog_lswi",
                "type": "create_valid_values_cog",
                "config": {"aoi": aoi, "index": "LSWI"},
            })

    if include_prep_inference:
        steps.append({
            "name": "prep_inference",
            "type": "prep_inference",
            "config": {
                "aoi": aoi,
                "run_dem": True,
                "run_ndvi": True,
                "run_lswi": True,
                "run_ndvi_script": False,
                "run_lswi_script": False,
            },
        })

    if include_s1_preprocess:
        steps.append({
            "name": "reproject_s1",
            "type": "reproject_s1",
            "config": {"aoi": aoi},
        })
        steps.append({
            "name": "extract_vv_vh",
            "type": "extract_vv_vh",
            "config": {"aoi": aoi},
        })

    if include_prepare_pairs:
        steps.append({
            "name": "prepare_pairs",
            "type": "prepare_pairs",
            "config": {"aoi": aoi},
        })

    if include_run_pairs:
        steps.append({
            "name": "run_pairs",
            "type": "run_pairs",
            "config": {"aoi": aoi},
        })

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
    
    # Single batch step (same end state as N× run_inference_slice; uses parallel workers).
    steps.append({
        "name": "run_inference_array",
        "type": "run_inference_array",
        "config": {
            "aoi": aoi,
            "num_slices": num_slices,
            "auto_train_if_missing": True,
        },
    })

    # Merge step (runs once at the end)
    steps.append({
        "name": "merge_inference_to_tif",
        "type": "merge_inference_to_tif",
        "config": {"aoi": aoi, "variant_tag": "xgb"},
    })
    
    return steps
