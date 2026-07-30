"""Pipeline orchestration service"""
from typing import Dict, List, Optional, Any, Tuple
from datetime import datetime
from calendar import monthrange
from sqlalchemy.orm import Session
import subprocess
import os
import sys
import shutil
from pathlib import Path
import runpy
import json
import hashlib
import time
import logging

from app.database import Job, JobStatus, PipelineExecution
from app.logging_handler import setup_logging
from app.config import settings
from app.services import config_store

class PipelineOrchestrator:
    """Orchestrates the execution of pipeline steps"""
    
    def __init__(self, db_session: Session):
        self.db_session = db_session
        
    def create_job(self, job_type: str, config: Dict[str, Any], pipeline_id: Optional[int] = None) -> Job:
        """Create a new job record"""
        job = Job(
            pipeline_id=int(pipeline_id) if pipeline_id is not None else None,
            job_type=job_type,
            status=JobStatus.PENDING,
            config=config
        )
        self.db_session.add(job)
        self.db_session.commit()
        self.db_session.refresh(job)
        return job

    @staticmethod
    def _is_missing(v: Any) -> bool:
        return v is None or v == "" or v == [] or v == {}

    @classmethod
    def _deep_merge(cls, base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
        """
        Recursive dict merge where `override` has priority.
        """
        out: Dict[str, Any] = dict(base or {})
        for k, v in (override or {}).items():
            if k in out and isinstance(out[k], dict) and isinstance(v, dict):
                out[k] = cls._deep_merge(out[k], v)
            else:
                out[k] = v
        return out

    def _find_resume_source_job(self, *, job: Job, step_type: str, config: Dict[str, Any]) -> Optional[Job]:
        """
        Resolve a source COMPLETED job for config resume.
        Priority:
          1) explicit resume_from_job_id
          2) explicit resume_from_pipeline_id (latest same step_type)
          3) current pipeline_id (latest same step_type)
          4) latest global same step_type if config is sparse or reuse_previous=True
        """
        resume_job_id = config.get("resume_from_job_id")
        resume_pipeline_id = config.get("resume_from_pipeline_id")
        reuse_previous = bool(config.get("reuse_previous", True))

        try:
            if resume_job_id is not None:
                src = self.db_session.query(Job).filter(Job.id == int(resume_job_id)).first()
                if src and src.status == JobStatus.COMPLETED:
                    return src
        except Exception:
            pass

        try:
            if resume_pipeline_id is not None:
                src = (
                    self.db_session.query(Job)
                    .filter(
                        Job.pipeline_id == int(resume_pipeline_id),
                        Job.job_type == str(step_type),
                        Job.status == JobStatus.COMPLETED,
                    )
                    .order_by(Job.completed_at.desc())
                    .first()
                )
                if src:
                    return src
        except Exception:
            pass

        try:
            if job.pipeline_id is not None:
                src = (
                    self.db_session.query(Job)
                    .filter(
                        Job.pipeline_id == int(job.pipeline_id),
                        Job.job_type == str(step_type),
                        Job.status == JobStatus.COMPLETED,
                        Job.id != int(job.id),
                    )
                    .order_by(Job.completed_at.desc())
                    .first()
                )
                if src:
                    return src
        except Exception:
            pass

        if reuse_previous:
            control_keys = {"resume_from_job_id", "resume_from_pipeline_id", "reuse_previous"}
            non_control = {k: v for k, v in (config or {}).items() if k not in control_keys}
            sparse = len(non_control) == 0 or all(self._is_missing(v) for v in non_control.values())
            if sparse:
                try:
                    src = (
                        self.db_session.query(Job)
                        .filter(
                            Job.job_type == str(step_type),
                            Job.status == JobStatus.COMPLETED,
                            Job.id != int(job.id),
                        )
                        .order_by(Job.completed_at.desc())
                        .first()
                    )
                    if src:
                        return src
                except Exception:
                    pass
        return None

    def _apply_config_var_defaults(self, *, step_type: str, config: Dict[str, Any], env_map: Dict[str, str]) -> Dict[str, Any]:
        """
        Fill missing step config fields from config_vars/env (best-effort).
        Current input still has highest priority.
        """
        out = dict(config or {})

        # Per-step default mapping: config_key -> config_var key
        default_maps: Dict[str, Dict[str, str]] = {
            "sentinel_download": {
                "WORKDIR": "WORKDIR_SENTINEL",
                "workdir": "WORKDIR_SENTINEL",
                "COLLECTION": "COLLECTION",
                "collection": "COLLECTION",
                "SEARCH_METHOD": "SEARCH_METHOD",
                "search_method": "SEARCH_METHOD",
                "OVERLAP": "OVERLAP",
                "overlap": "OVERLAP",
            },
            "rs_preprocessing": {
                "workdir": "BALI_BASE_DIR",
                "year": "DATA_YEAR",
                "frequency": "FREQUENCY",
                "sensor": "SENSOR",
                "index": "INDEX",
            },
            "rice_inference": {
                "aoi": "BALI_AOI_NAMES",
                "xgb_model_path": "XGB_MODEL_PATH",
                "pinned_xgb_model_path": "XGB_MODEL_PATH",
            },
            "geoserver_publish": {
                "input_dir": "OUT_INFER_TIF_DIR",
                "output_dir": "GEOSERVER_OUT_DIR",
            },
        }

        m = default_maps.get(str(step_type), {})
        for cfg_key, env_key in m.items():
            if self._is_missing(out.get(cfg_key)):
                val = env_map.get(env_key)
                if val is not None and str(val).strip() != "":
                    if cfg_key in ("year", "frequency"):
                        try:
                            out[cfg_key] = int(str(val))
                        except Exception:
                            out[cfg_key] = val
                    elif cfg_key in ("OVERLAP", "overlap"):
                        try:
                            out[cfg_key] = float(str(val))
                        except Exception:
                            out[cfg_key] = val
                    else:
                        out[cfg_key] = val

        # Fill `frequency` from VALID_VALUES_FREQUENCY for any step type that consumes a
        # composite cadence: rs_preprocessing (Step 2 mosaic/count_valid/COG) and
        # prep_inference / rice_inference (Step 3 prep_ndvi/prep_lswi window composites).
        # Keeping this here ensures the temporal-window code in prep_ndvi/prep_lswi sees
        # the same cadence that produced the mosaic_imageries layout.
        if str(step_type) in ("rs_preprocessing", "prep_inference", "rice_inference") and self._is_missing(out.get("frequency")):
            for k in ("VALID_VALUES_FREQUENCY", "FREQUENCY"):
                val = (env_map or {}).get(k)
                if val is not None and str(val).strip() != "":
                    try:
                        out["frequency"] = int(str(val))
                        break
                    except Exception:
                        pass

        # YEARS / years fallback from DATA_YEAR (single-item list)
        # Only apply when both year and time-bounds are absent.
        # If TIME_BOUNDS is explicitly provided (e.g. UI year/month selection),
        # do not backfill YEARS from DATA_YEAR because it can create conflicts.
        if str(step_type) == "sentinel_download":
            year_val = env_map.get("DATA_YEAR")
            has_time_bounds = not self._is_missing(out.get("TIME_BOUNDS")) or not self._is_missing(out.get("time_bounds"))
            if (not has_time_bounds) and year_val is not None and str(year_val).strip():
                try:
                    y = int(str(year_val))
                    if self._is_missing(out.get("YEARS")):
                        out["YEARS"] = [y]
                    if self._is_missing(out.get("years")):
                        out["years"] = [y]
                except Exception:
                    pass

        return out

    def _resolve_step_config(self, *, job: Job, step_type: str, config: Dict[str, Any]) -> Dict[str, Any]:
        """
        Resolve step config with precedence:
          current input > previous successful job config > config_vars defaults
        """
        current = dict(config or {})
        source_job = self._find_resume_source_job(job=job, step_type=step_type, config=current)
        prev_cfg = dict(source_job.config or {}) if source_job and isinstance(source_job.config, dict) else {}
        merged = self._deep_merge(prev_cfg, current)

        # Step 1: a resumed TIME_BOUNDS from an older sentinel_download must not override
        # fresh YEARS/years from this pipeline step (otherwise UI "2025" still downloads 2024).
        if str(step_type) == "sentinel_download":
            y_incoming = self._to_int_list(current.get("YEARS") or current.get("years"))
            tb_incoming = current.get("TIME_BOUNDS") or current.get("time_bounds")
            if y_incoming and not tb_incoming:
                merged.pop("TIME_BOUNDS", None)
                merged.pop("time_bounds", None)

        # pull DB-backed config vars (also keeps os.environ in sync)
        try:
            env_map = config_store.refresh(db_session=self.db_session)
        except Exception:
            env_map = {}
        merged = self._apply_config_var_defaults(step_type=step_type, config=merged, env_map=env_map or {})

        # Preserve resolver control keys for observability, but do not pass downstream as functional params
        merged["resume_from_job_id"] = current.get("resume_from_job_id")
        merged["resume_from_pipeline_id"] = current.get("resume_from_pipeline_id")
        merged["reuse_previous"] = current.get("reuse_previous", True)
        merged["_resolved_from_job_id"] = int(source_job.id) if source_job else None
        return merged

    @staticmethod
    def _with_resolution_metadata(meta: Dict[str, Any], resolved_config: Dict[str, Any]) -> Dict[str, Any]:
        out = dict(meta or {})
        out["resolved_from_job_id"] = resolved_config.get("_resolved_from_job_id")
        out["resolved_resume_from_job_id"] = resolved_config.get("resume_from_job_id")
        out["resolved_resume_from_pipeline_id"] = resolved_config.get("resume_from_pipeline_id")
        out["resolved_reuse_previous"] = resolved_config.get("reuse_previous", True)
        out["resolved_config"] = dict(resolved_config or {})
        return out

    @staticmethod
    def _to_int_list(raw: Any) -> List[int]:
        if raw is None:
            return []
        if isinstance(raw, int):
            return [int(raw)]
        if isinstance(raw, str):
            s = raw.strip()
            if not s:
                return []
            if s.startswith("[") and s.endswith("]"):
                try:
                    loaded = json.loads(s)
                    return PipelineOrchestrator._to_int_list(loaded)
                except Exception:
                    pass
            out: List[int] = []
            for tok in s.split(","):
                tok = tok.strip().strip("'").strip('"')
                if not tok:
                    continue
                try:
                    out.append(int(tok))
                except Exception:
                    continue
            return out
        if isinstance(raw, (list, tuple, set)):
            out: List[int] = []
            for item in raw:
                try:
                    out.append(int(item))
                except Exception:
                    continue
            return out
        return []

    @staticmethod
    def _parse_time_bound(raw: Any) -> Optional[datetime]:
        """Parse one Step-1 TIME_BOUNDS / time_bounds entry (string or datetime-like)."""
        if raw is None:
            return None
        if isinstance(raw, datetime):
            return raw
        s = str(raw).strip()
        if not s:
            return None
        s = s.replace("Z", "").strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            n = 19 if "%H" in fmt else 10
            try:
                return datetime.strptime(s[:n], fmt)
            except ValueError:
                continue
        try:
            return datetime.fromisoformat(s.replace(" ", "T")[:19])
        except ValueError:
            return None

    @staticmethod
    def _pinned_year_from_step1_config(step1_cfg: Dict[str, Any]) -> Optional[int]:
        """
        Calendar year used to pin .../s1/<YEAR>/ for Step 3.

        Prefer explicit YEARS/years (max). If absent, derive from TIME_BOUNDS/time_bounds
        as max(start.year, end.year) so Step-1 configs that only set a date window still pin
        the correct folder (UI often omits YEARS).
        """
        if not isinstance(step1_cfg, dict):
            return None
        ys = PipelineOrchestrator._to_int_list(step1_cfg.get("YEARS") or step1_cfg.get("years"))
        if ys:
            return max(ys)
        tb = step1_cfg.get("TIME_BOUNDS") or step1_cfg.get("time_bounds")
        if not tb or not isinstance(tb, (list, tuple)) or len(tb) < 2:
            return None
        t0 = PipelineOrchestrator._parse_time_bound(tb[0])
        t1 = PipelineOrchestrator._parse_time_bound(tb[1])
        if t0 is None or t1 is None:
            return None
        return max(t0.year, t1.year)

    def _resolve_related_job(self, *, current_job: Job, explicit_job_id: Any, job_type: str) -> Optional[Job]:
        """
        Resolve an upstream job by explicit ID first, then by current pipeline relation.

        explicit_job_id may be a Job.id *or* a PipelineExecution.id (UI often sends pipeline_* ids);
        in the latter case we pick the latest job of job_type in that pipeline.
        """
        jt = str(job_type)
        try:
            if explicit_job_id is not None:
                iid = int(explicit_job_id)
                src = self.db_session.query(Job).filter(Job.id == iid, Job.job_type == jt).first()
                if src:
                    return src
                src = (
                    self.db_session.query(Job)
                    .filter(Job.pipeline_id == iid, Job.job_type == jt)
                    .order_by(Job.completed_at.desc(), Job.id.desc())
                    .first()
                )
                if src:
                    return src
        except Exception:
            pass
        try:
            if current_job.pipeline_id is not None:
                return (
                    self.db_session.query(Job)
                    .filter(
                        Job.pipeline_id == int(current_job.pipeline_id),
                        Job.job_type == jt,
                    )
                    .order_by(Job.completed_at.desc(), Job.id.desc())
                    .first()
                )
        except Exception:
            pass
        return None

    def _resolve_prior_pipeline_job(self, *, current_job: Job, job_type: str) -> Optional[Job]:
        """
        Latest job of `job_type` in the same pipeline that was created *before* `current_job`
        (lower Job.id). Use this so Step 2 binds to the Step 1 run that precedes it in the same
        pipeline, instead of "most recently completed" sentinel_download which can be a stray rerun.
        """
        jt = str(job_type)
        try:
            if current_job.pipeline_id is None:
                return None
            return (
                self.db_session.query(Job)
                .filter(
                    Job.pipeline_id == int(current_job.pipeline_id),
                    Job.job_type == jt,
                    Job.id < int(current_job.id),
                )
                .order_by(Job.id.desc())
                .first()
            )
        except Exception:
            return None

    def _resolve_sentinel_download_for_rs_preprocessing(self, *, current_job: Job, explicit_job_id: Any) -> Optional[Job]:
        """
        Resolve Step 1 for RS preprocessing: explicit job/pipeline id first, then the sentinel_download
        job that precedes this job in the same pipeline (by Job.id), then legacy latest-in-pipeline.
        """
        jt = "sentinel_download"
        try:
            if explicit_job_id is not None:
                iid = int(explicit_job_id)
                src = self.db_session.query(Job).filter(Job.id == iid, Job.job_type == jt).first()
                if src:
                    return src
                src = (
                    self.db_session.query(Job)
                    .filter(Job.pipeline_id == iid, Job.job_type == jt)
                    .order_by(Job.completed_at.desc(), Job.id.desc())
                    .first()
                )
                if src:
                    return src
        except Exception:
            pass

        prior = self._resolve_prior_pipeline_job(current_job=current_job, job_type=jt)
        if prior:
            return prior

        try:
            if current_job.pipeline_id is not None:
                return (
                    self.db_session.query(Job)
                    .filter(
                        Job.pipeline_id == int(current_job.pipeline_id),
                        Job.job_type == jt,
                    )
                    .order_by(Job.completed_at.desc(), Job.id.desc())
                    .first()
                )
        except Exception:
            pass
        return None

    @staticmethod
    def _normalize_rice_job_pin_aliases(config: Dict[str, Any]) -> None:
        """
        Accept step2_job_id | rs_preprocessing_job_id | STEP2_JOB_ID and
        training_job_id | rice_training_job_id; mirror keys for APIs/clients.
        """
        if not isinstance(config, dict):
            return
        s2 = config.get("step2_job_id")
        if s2 is None:
            s2 = config.get("rs_preprocessing_job_id")
        if s2 is None:
            s2 = config.get("STEP2_JOB_ID")
        if s2 is not None:
            config["step2_job_id"] = s2
            config.setdefault("rs_preprocessing_job_id", s2)
            config.setdefault("STEP2_JOB_ID", s2)
        tid = config.get("training_job_id")
        if tid is None:
            tid = config.get("rice_training_job_id")
        if tid is not None:
            config["training_job_id"] = tid
            config.setdefault("rice_training_job_id", tid)

    @staticmethod
    def _primary_aoi_for_rice_step(config: Dict[str, Any], steps: Any, fallback: str = "Tabanan") -> str:
        a = config.get("aoi")
        if a:
            if isinstance(a, list) and a:
                s0 = str(a[0]).strip()
                return s0 or fallback
            s = str(a).strip()
            if s:
                return s.split(",")[0].strip() or fallback
        if isinstance(steps, list):
            for st in steps:
                if not isinstance(st, dict):
                    continue
                sc = st.get("config")
                if not isinstance(sc, dict):
                    continue
                ax = sc.get("aoi")
                if ax:
                    if isinstance(ax, list) and ax:
                        return str(ax[0]).strip() or fallback
                    return str(ax).split(",")[0].strip() or fallback
        return fallback

    def _rs_preprocessing_config_subset(self, step2_job: Optional[Job]) -> Dict[str, Any]:
        if not step2_job:
            return {}
        merged: Dict[str, Any] = {}
        if isinstance(step2_job.config, dict):
            merged.update(step2_job.config)
        md = step2_job.job_metadata if isinstance(step2_job.job_metadata, dict) else {}
        rc = md.get("resolved_config")
        if isinstance(rc, dict):
            merged = {**merged, **rc}
        keys = (
            "year",
            "years",
            "months",
            "YEARS",
            "MONTHS",
            "sensor",
            "index",
            "collections",
            "option",
            "bounds",
            "time_bounds",
            "workdir",
            "path",
        )
        return {k: merged[k] for k in keys if k in merged and merged[k] is not None}

    @staticmethod
    def _year_from_step2_subset(rs_sub: Optional[Dict[str, Any]]) -> Optional[int]:
        """Calendar year Step 2 used for S30/L30 mosaics (prefer explicit year, else YEARS max)."""
        if not isinstance(rs_sub, dict):
            return None
        raw = rs_sub.get("year")
        if raw is not None:
            try:
                return int(raw)
            except (TypeError, ValueError):
                pass
        ys = PipelineOrchestrator._to_int_list(rs_sub.get("YEARS") or rs_sub.get("years"))
        if ys:
            return max(ys)
        return None

    @staticmethod
    def _normalize_collections_uc(collection: Any) -> List[str]:
        if isinstance(collection, (list, tuple, set)):
            cols = [str(c).upper() for c in collection]
        else:
            cols = [str(collection).upper()]
        out: List[str] = []
        seen: set = set()
        for c in cols:
            if c in ("HLS", "HLS_ALL", "ALL", "HLSBOTH", "HLS_BOTH"):
                for x in ("HLSS30", "HLSL30"):
                    if x not in seen:
                        out.append(x)
                        seen.add(x)
            elif c not in seen:
                out.append(c)
                seen.add(c)
        return out

    def _step1_years_from_config(self, cfg: Dict[str, Any]) -> List[int]:
        ys = self._to_int_list(cfg.get("YEARS") or cfg.get("years"))
        if ys:
            return sorted(ys)
        pinned = self._pinned_year_from_step1_config(cfg)
        return [int(pinned)] if pinned is not None else []

    def _assert_step1_s1_geotiffs(
        self,
        *,
        collections: Any,
        outdir_base: str,
        step1_cfg: Dict[str, Any],
        logger: Optional[Any] = None,
    ) -> None:
        """Fail fast when S1 was requested but Step 1 produced no raw GeoTIFFs."""
        from app.services.rice_mapper_lib.models.s1_preprocess import (
            _s1_zip_hint,
            resolve_s1_geotiff_input_dir,
        )

        cols_uc = self._normalize_collections_uc(collections)
        if "S1" not in cols_uc:
            return
        years = self._step1_years_from_config(step1_cfg)
        pref_year = max(years) if years else self._pinned_year_from_step1_config(step1_cfg)
        s1_base = Path(str(outdir_base)) / "s1"
        resolved, how = resolve_s1_geotiff_input_dir(s1_base, preferred_year=pref_year)
        if resolved is not None:
            if logger:
                logger.info(
                    f"Step 1 S1 validation OK: {len(list(resolved.glob('*.tif')))} GeoTIFF(s) under "
                    f"{resolved} ({how})"
                )
            return
        hint = _s1_zip_hint(s1_base, preferred_year=pref_year)
        raise RuntimeError(
            f"Step 1 requested S1 but no S1 GeoTIFFs found under {s1_base} "
            f"for year(s)={years or [pref_year]}.{hint} "
            "Check worker-sentinel logs for S1 download/SNAP failures, then re-run Step 1."
        )

    def _step1_outputs_present_on_disk(
        self,
        *,
        collections: Any,
        outdir_base: str,
        step1_cfg: Dict[str, Any],
    ) -> bool:
        """True when Step-1 collections have usable artifacts on disk (idempotent re-runs)."""
        cols = self._normalize_collections_uc(collections)
        if not cols:
            return False
        base = Path(str(outdir_base))
        years = self._step1_years_from_config(step1_cfg)
        if not years:
            pinned = self._pinned_year_from_step1_config(step1_cfg)
            years = [int(pinned)] if pinned is not None else []

        subdir_by_col = {
            "HLSS30": "hlss30",
            "HLSL30": "hlsl30",
            "ECO_L2T_STARS": "eco",
        }
        for col in cols:
            if col == "S1":
                from app.services.rice_mapper_lib.models.s1_preprocess import resolve_s1_geotiff_input_dir

                pref = max(years) if years else None
                resolved, _ = resolve_s1_geotiff_input_dir(base / "s1", preferred_year=pref)
                if resolved is not None:
                    return True
            elif col in subdir_by_col:
                sub = subdir_by_col[col]
                scan_years = years or [int(config_store.get_int("DATA_YEAR", 2024))]
                for y in scan_years:
                    d = base / sub / str(y)
                    if d.is_dir() and any(d.glob("*.tif")):
                        return True
            elif col == "S2":
                scan_years = years or [int(config_store.get_int("DATA_YEAR", 2024))]
                for y in scan_years:
                    d = base / "s2" / str(y)
                    if d.is_dir() and (any(d.glob("*.tif")) or any(d.glob("*.SAFE.zip")) or any(d.glob("*.zip"))):
                        return True
        return False

    def _step1_job_from_pipeline_results(
        self,
        results: Dict[str, Any],
        pipeline_id: int,
    ) -> Optional[Job]:
        step1_result = results.get("sentinel_download") or results.get("sentinel_process") or {}
        jid = step1_result.get("job_id")
        if jid is not None:
            try:
                job = self.db_session.query(Job).filter(Job.id == int(jid)).first()
                if job is not None:
                    return job
            except Exception:
                pass
        try:
            return (
                self.db_session.query(Job)
                .filter(
                    Job.pipeline_id == int(pipeline_id),
                    Job.job_type.in_(["sentinel_download", "sentinel_process"]),
                    Job.status == JobStatus.COMPLETED,
                )
                .order_by(Job.completed_at.desc(), Job.id.desc())
                .first()
            )
        except Exception:
            return None

    def _backfill_step_config_from_step1(
        self,
        step_config: Dict[str, Any],
        step1_job: Job,
        *,
        step_type: str,
    ) -> Dict[str, Any]:
        """Align master-pipeline downstream steps with the Step-1 job that actually ran."""
        out = dict(step_config or {})
        step1_cfg = dict(step1_job.config or {}) if isinstance(step1_job.config, dict) else {}
        step1_md = dict(step1_job.job_metadata or {}) if isinstance(step1_job.job_metadata, dict) else {}

        pinned = self._pinned_year_from_step1_config(step1_cfg)
        if pinned is not None:
            if step_type == "rs_preprocessing":
                out.setdefault("year", int(pinned))
            elif step_type in ("rice_training", "rice_inference"):
                out.setdefault("data_year", int(pinned))
                out.setdefault("rs_year", int(pinned))
                out.setdefault("year", int(pinned))
            elif step_type == "geoserver_publish":
                ys = self._to_int_list(step1_cfg.get("YEARS") or step1_cfg.get("years"))
                if ys:
                    out.setdefault("years", sorted(set(ys)))

        ms = self._to_int_list(step1_cfg.get("MONTHS") or step1_cfg.get("months"))
        if ms and step_type == "geoserver_publish":
            out.setdefault("months", sorted(set(ms)))

        cols = step1_cfg.get("COLLECTION") or step1_cfg.get("collection")
        if cols:
            if step_type == "geoserver_publish":
                out.setdefault("collection", cols)
            if step_type == "rs_preprocessing" and not out.get("collection") and not out.get("collections"):
                out["collections"] = cols

        out.setdefault("step1_job_id", int(step1_job.id))

        if step1_md.get("outdir_base"):
            out.setdefault("sentinel_downloads_base", step1_md.get("outdir_base"))

        return out

    def _resolve_optical_feature_year(
        self,
        *,
        config: Dict[str, Any],
        pinned_year: Optional[int],
        step2_year: Optional[int],
    ) -> Tuple[int, str]:
        """
        Year for merge_year / NDVI|LSWI COGs / model feature suffixes.

        Prefer explicit Step-3 config, then Step-2 mosaic year, then Step-1 pin,
        and only then the global DATA_YEAR env/DB default (often stale vs pipeline years).
        """
        for key in ("data_year", "feature_data_year", "rs_year", "year"):
            raw = config.get(key)
            if raw is None or raw == "":
                continue
            try:
                return int(raw), key
            except (TypeError, ValueError):
                continue
        if step2_year is not None:
            return int(step2_year), "step2_year"
        if pinned_year is not None:
            return int(pinned_year), "step1_pinned_year"
        return int(config_store.get_int("DATA_YEAR", 2024)), "DATA_YEAR"

    def _resolve_pinned_model_for_inference(
        self,
        *,
        job: Job,
        config: Dict[str, Any],
        model_key: Optional[str],
        keyed_path_str: str,
    ) -> Optional[str]:
        def _resolve_model_path(raw: Any) -> str:
            s = str(raw or "").strip()
            if not s:
                return ""
            expanded = os.path.expandvars(os.path.expanduser(s))
            # Best-effort explicit replacements for container paths.
            base_dir = str(getattr(settings, "BALI_BASE_DIR", "") or "").strip()
            if base_dir:
                expanded = expanded.replace("${BALI_BASE_DIR}", base_dir).replace("$BALI_BASE_DIR", base_dir)
            return expanded

        settings_extra = (getattr(settings, "model_extra", {}) or {})

        # Explicit config wins, then runtime env/config vars.
        for k in ("xgb_model_path", "pinned_xgb_model_path"):
            v = _resolve_model_path(config.get(k))
            if v and Path(v).exists():
                return v
        for raw in (
            os.environ.get("XGB_MODEL_PATH"),
            config_store.get_str("XGB_MODEL_PATH", ""),
            getattr(settings, "XGB_MODEL_PATH", ""),
            settings_extra.get("XGB_MODEL_PATH", ""),
        ):
            v = _resolve_model_path(raw)
            if v and Path(v).exists():
                return v
        mk = str(model_key).strip() if model_key else ""
        tid = config.get("training_job_id") or config.get("rice_training_job_id")
        if tid is not None:
            try:
                tj = self.db_session.query(Job).filter(Job.id == int(tid)).first()
            except Exception:
                tj = None
            if tj and tj.status == JobStatus.COMPLETED:
                md = tj.job_metadata if isinstance(tj.job_metadata, dict) else {}
                mp = md.get("model_path")
                tmk = md.get("model_key")
                if mp and Path(str(mp)).exists():
                    if not mk:
                        return str(mp)
                    if tmk is None or str(tmk) == mk:
                        return str(mp)
        pid = job.pipeline_id
        if pid is not None:
            rows = (
                self.db_session.query(Job)
                .filter(
                    Job.pipeline_id == int(pid),
                    Job.job_type == "rice_training",
                    Job.status == JobStatus.COMPLETED,
                )
                .order_by(Job.id.desc())
                .all()
            )
            for rj in rows:
                md = rj.job_metadata if isinstance(rj.job_metadata, dict) else {}
                mp = md.get("model_path")
                if not mp or not Path(str(mp)).exists():
                    continue
                if not mk:
                    return str(mp)
                if str(md.get("model_key") or "") == mk:
                    return str(mp)
        if keyed_path_str and Path(keyed_path_str).exists():
            return keyed_path_str
        return None

    @staticmethod
    def _collect_path_strings(obj: Any) -> List[str]:
        """
        Recursively collect filesystem-like path strings from nested structures.
        """
        out: List[str] = []
        if obj is None:
            return out
        if isinstance(obj, str):
            s = obj.strip()
            if s and ("/" in s or "\\" in s):
                out.append(s)
            return out
        if isinstance(obj, dict):
            for v in obj.values():
                out.extend(PipelineOrchestrator._collect_path_strings(v))
            return out
        if isinstance(obj, (list, tuple, set)):
            for v in obj:
                out.extend(PipelineOrchestrator._collect_path_strings(v))
            return out
        return out

    @staticmethod
    def _queue_for_step(step_type: str) -> str:
        st = str(step_type or "").strip()
        if st in ("sentinel_download", "sentinel_process"):
            return "sentinel_download"
        if st in ("rs_preprocessing", "rice_training", "rice_inference"):
            return st
        return "default"

    def _enqueue_step_job(self, *, job: Job, step_type: str, config: Dict[str, Any]) -> Optional[str]:
        """
        Enqueue step execution to RQ worker queue. Returns RQ job id on success.
        """
        from app.redis_client import get_queue
        from app.rq_tasks import enqueue_kwargs, run_job_task

        qname = self._queue_for_step(step_type)
        q = get_queue(qname)
        rq_job = q.enqueue(
            run_job_task,
            int(job.id),
            str(step_type),
            dict(config or {}),
            **enqueue_kwargs(),
        )
        return str(rq_job.id)

    def _wait_for_job_terminal(self, *, job_id: int, pipeline: Optional[PipelineExecution] = None, poll_seconds: float = 2.0) -> Job:
        """
        Poll DB until job reaches terminal status. If pipeline is cancelled, mark pending job cancelled.
        """
        while True:
            self.db_session.expire_all()
            job = self.db_session.query(Job).filter(Job.id == int(job_id)).first()
            if job is None:
                raise RuntimeError(f"Job {job_id} not found while waiting for completion")
            if job.status in (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED):
                return job

            if pipeline is not None:
                self.db_session.refresh(pipeline)
                if pipeline.status == JobStatus.CANCELLED and job.status == JobStatus.PENDING:
                    job.status = JobStatus.CANCELLED
                    job.completed_at = datetime.utcnow()
                    self.db_session.commit()
                    return job

            time.sleep(max(0.5, float(poll_seconds)))

    def _record_artifacts(
        self,
        *,
        pipeline_id: Optional[int],
        job_id: Optional[int],
        step_type: str,
        paths: List[str],
        artifact_type: str = "file",
        collection: Optional[str] = None,
        extra: Optional[Dict[str, Any]] = None,
        max_paths: int = 250,
    ) -> None:
        """
        Best-effort insert into `pipeline_artifacts` for observability + cleanup wiring.
        Large Step-1 downloads can list thousands of files; cap inserts to avoid blocking
        job completion on slow filesystem stat + bulk DB writes.
        """
        try:
            from app.database import PipelineArtifact

            all_paths = [str(p) for p in (paths or []) if str(p).strip()]
            if len(all_paths) > int(max_paths):
                all_paths = all_paths[: int(max_paths)]

            for p in all_paths:
                pp = Path(str(p))
                if not pp.exists():
                    continue
                size = None
                try:
                    if pp.is_file():
                        size = int(pp.stat().st_size)
                except Exception:
                    size = None

                filename = pp.name
                row = PipelineArtifact(
                    pipeline_id=int(pipeline_id) if pipeline_id is not None else None,
                    job_id=int(job_id) if job_id is not None else None,
                    step_type=str(step_type),
                    artifact_type=str(artifact_type),
                    collection=str(collection) if collection else None,
                    filename=str(filename),
                    path=str(pp),
                    size_bytes=size,
                    extra=extra or None,
                )
                self.db_session.add(row)
            if all_paths:
                self.db_session.commit()
        except Exception:
            try:
                self.db_session.rollback()
            except Exception:
                pass

    @staticmethod
    def _summarize_download_paths(paths: List[str], *, max_stored: int = 200) -> Dict[str, Any]:
        """Keep job_metadata bounded when Step-1 downloads thousands of granules."""
        items = [str(p) for p in (paths or []) if str(p).strip()]
        total = len(items)
        if total <= int(max_stored):
            return {
                "downloaded_files": items,
                "downloaded_filenames": [Path(p).name for p in items],
                "downloaded_files_total": total,
                "downloaded_files_truncated": False,
            }
        head = items[: int(max_stored)]
        return {
            "downloaded_files": head,
            "downloaded_filenames": [Path(p).name for p in head],
            "downloaded_files_total": total,
            "downloaded_files_truncated": True,
        }

    def _refresh_env(self):
        """
        Refresh runtime environment variables from Postgres `config_vars`.

        We intentionally do NOT reload `.env` at runtime anymore. `.env` should be treated as
        static/container-level configuration, while runtime-editable variables (AOI_SLUG, BALI_*, etc.)
        live in the database and are updated via `/api/config`.
        """
        try:
            # Refresh config cache (DB-backed), and keep os.environ updated for any downstream tools
            # that still read environment variables (third-party libs / subprocess).
            resolved = config_store.refresh(db_session=self.db_session)
            os.environ.update({k: str(v) for k, v in (resolved or {}).items()})
        except Exception:
            # Non-fatal: allow running even if DB isn't reachable
            pass

    def _run_python_script(self, script_path: Path, argv: List[str], cwd: Path):
        """
        Run a python script as __main__ in-process, but re-runnable (avoids import caching issues).
        """
        original_cwd = os.getcwd()
        original_argv = sys.argv[:]
        try:
            os.chdir(str(cwd))
            sys.argv = argv
            runpy.run_path(str(script_path), run_name="__main__")
        finally:
            sys.argv = original_argv
            os.chdir(original_cwd)

    def _normalize_sentinel_config(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """
        Sentinel toolkit test job expects UPPERCASE keys:
        WORKDIR, BOUNDS, YEARS, MONTHS, COLLECTION, SEARCH_METHOD, OVERLAP
        """
        def pick(*keys, default=None):
            for k in keys:
                if k in config and config.get(k) not in (None, ""):
                    return config.get(k)
            return default

        workdir = pick("WORKDIR", "workdir", default=os.getcwd())
        # Make WORKDIR absolute and container-friendly. If a relative path like "sentinel_downloads"
        # is provided (e.g. from the UI), resolve it under /app/data (or configured base dir).
        if workdir and not Path(str(workdir)).is_absolute():
            base_dir = Path(getattr(settings, "DATA_BASE_DIR", None) or getattr(settings, "BALI_BASE_DIR", None) or "/app/data")
            workdir = str((base_dir / str(workdir)).resolve())
        else:
            workdir = str(Path(str(workdir)).resolve())
        bounds = pick("BOUNDS", "bounds")
        years = pick("YEARS", "years")
        months = pick("MONTHS", "months")
        collection = pick("COLLECTION", "collection", "colletion")
        search_method = pick("SEARCH_METHOD", "search_method", default="intersect")
        overlap = pick("OVERLAP", "overlap", default=10.0)

        normalized = dict(config)
        normalized.update(
            {
                "WORKDIR": workdir,
                "BOUNDS": bounds,
                "YEARS": years,
                "MONTHS": months,
                "COLLECTION": collection,
                "SEARCH_METHOD": search_method,
                "OVERLAP": overlap,
                # Also provide lowercase for our own code paths
                "workdir": workdir,
                "bounds": bounds,
                "years": years,
                "months": months,
                "collection": collection,
                "search_method": search_method,
                "overlap": overlap,
            }
        )
        return normalized
    
    def execute_sentinel_download(self, job: Job, config: Dict[str, Any]):
        """Execute Sentinel data download and processing"""
        self._refresh_env()
        job.status = JobStatus.RUNNING
        job.started_at = datetime.utcnow()
        config = self._resolve_step_config(job=job, step_type="sentinel_download", config=config or {})
        job.config = dict(config)
        self.db_session.commit()
        
        std_logger = None
        
        try:
            # Setup logging with job context
            std_logger, _compat_logger = setup_logging(
                self.db_session, 
                "sentinel_toolkit",
                job.id,
                settings.LOG_LEVEL
            )
            
            collection = config.get("COLLECTION") or config.get("collection", "HLS")
            
            # Set working directory if specified
            workdir = config.get("WORKDIR") or config.get("workdir", os.getcwd())
            # If workdir is relative (e.g. "sentinel_downloads"), resolve it under the data base dir
            # so subprocess(cwd=...) always points to a real path inside the container.
            if workdir and not os.path.isabs(str(workdir)):
                base_dir = Path(getattr(settings, "DATA_BASE_DIR", None) or getattr(settings, "BALI_BASE_DIR", None) or "/app/data")
                workdir = str((base_dir / str(workdir)).resolve())
            # Convert to absolute path for subprocess (no-op if already absolute)
            workdir = os.path.abspath(str(workdir))
            os.makedirs(workdir, exist_ok=True)
            # IMPORTANT: avoid os.chdir() here. Background jobs changing the process working directory
            # can break unrelated routes (e.g. /config) that used to rely on relative paths.
            # The unified downloader uses absolute paths (WORKDIR/OUTDIR_BASE), so cwd is unnecessary.
            # Unified Step 1 downloader (HLS/ECO + S1/S2) routed through `app/services/hls_download.py`
            bounds = config.get("BOUNDS") or config.get("bounds")
            if not bounds:
                raise ValueError("BOUNDS must be provided for downloads")

            dl_config: Dict[str, Any] = {
                "WORKDIR": workdir,
                "OUTDIR_BASE": str(Path(settings.SENTINEL_DOWNLOADS_DIR)),
                "BOUNDS": bounds,
                "COLLECTION": collection,
                "OPTION": config.get("OPTION") or config.get("option", "fetch"),
                "SEARCH_METHOD": config.get("SEARCH_METHOD") or config.get("search_method", "intersect"),
                "OVERLAP": float(config.get("OVERLAP") or config.get("overlap", 10.0)),
            }

            # TIME_BOUNDS is required by the unified downloader for both HLS/ECO and S1/S2.
            # Resolve YEARS/MONTHS first, then build a derived bounds window.
            # If explicit TIME_BOUNDS exists, trust it as source-of-truth.
            years = config.get("YEARS") or config.get("years") or [2024]
            months = config.get("MONTHS") or config.get("months") or list(range(1, 13))

            if isinstance(years, (int, str)):
                years = [int(years)]
            elif isinstance(years, list):
                years = [int(y) for y in years]
            else:
                years = [2024]

            if isinstance(months, (int, str)):
                months = [int(months)]
            elif isinstance(months, list):
                months = [int(m) for m in months]
            else:
                months = list(range(1, 13))

            years = sorted(years)
            months = sorted(months)
            start_date = datetime(int(years[0]), int(months[0]), 1)
            last_d = monthrange(int(years[-1]), int(months[-1]))[1]
            end_date = datetime(int(years[-1]), int(months[-1]), last_d)
            derived_time_bounds = [
                start_date.strftime("%Y-%m-%d %H:%M:%S"),
                end_date.strftime("%Y-%m-%d %H:%M:%S"),
            ]

            time_bounds = config.get("TIME_BOUNDS") or config.get("time_bounds")
            if not time_bounds:
                dl_config["TIME_BOUNDS"] = derived_time_bounds
            else:
                if isinstance(time_bounds, (list, tuple)) and len(time_bounds) == 2:
                    dl_config["TIME_BOUNDS"] = [str(time_bounds[0]), str(time_bounds[1])]
                else:
                    raise ValueError(f"TIME_BOUNDS must be a list of two datetime strings, got: {time_bounds}")

            # Persist a fully usable Step-1 config for downstream Step-2/Step-3 consumers:
            # ensure both TIME_BOUNDS and YEARS/MONTHS are present in job.config.
            persisted_cfg = dict(config or {})
            persisted_cfg["TIME_BOUNDS"] = list(dl_config["TIME_BOUNDS"])
            persisted_cfg["time_bounds"] = list(dl_config["TIME_BOUNDS"])
            years_norm = self._to_int_list(persisted_cfg.get("YEARS") or persisted_cfg.get("years"))
            months_norm = self._to_int_list(persisted_cfg.get("MONTHS") or persisted_cfg.get("months"))
            if not years_norm or not months_norm:
                t0 = self._parse_time_bound(dl_config["TIME_BOUNDS"][0])
                t1 = self._parse_time_bound(dl_config["TIME_BOUNDS"][1])
                if t0 and t1:
                    years_norm = years_norm or sorted({int(t0.year), int(t1.year)})
                    if not months_norm:
                        if int(t0.year) == int(t1.year):
                            months_norm = list(range(int(t0.month), int(t1.month) + 1))
                        else:
                            months_norm = sorted({int(t0.month), int(t1.month)})
            if years_norm:
                persisted_cfg["YEARS"] = list(years_norm)
                persisted_cfg["years"] = list(years_norm)
            if months_norm:
                persisted_cfg["MONTHS"] = list(months_norm)
                persisted_cfg["months"] = list(months_norm)
            job.config = persisted_cfg
            self.db_session.commit()

            std_logger.info(f"Download config: {dl_config}")

            from app.services.hls_download import download_collections

            # -----------------------------------------------------------------
            # Step 1 caching / idempotency:
            # If the same params were previously run and all downloaded files still exist on disk,
            # skip the download and reuse the prior job's file list.
            # -----------------------------------------------------------------
            def _normalize_collection_for_cache(c: Any) -> List[str]:
                if isinstance(c, (list, tuple, set)):
                    cols = [str(x).upper() for x in c]
                else:
                    cols = [str(c).upper()]
                normalized: List[str] = []
                for x in cols:
                    if x in ("HLS", "HLS_ALL", "ALL", "HLSBOTH", "HLS_BOTH"):
                        normalized.extend(["HLSS30", "HLSL30"])
                    else:
                        normalized.append(x)
                # de-dupe keep order
                seen = set()
                out: List[str] = []
                for x in normalized:
                    if x not in seen:
                        out.append(x)
                        seen.add(x)
                return out

            def _cache_key(cfg: Dict[str, Any]) -> str:
                bounds_ = cfg.get("BOUNDS")
                tb = cfg.get("TIME_BOUNDS") or []
                tb_norm = [str(tb[0])[:10], str(tb[1])[:10]] if isinstance(tb, list) and len(tb) == 2 else tb
                payload = {
                    "bounds": bounds_,
                    "time_bounds": tb_norm,
                    "collection": _normalize_collection_for_cache(cfg.get("COLLECTION")),
                    "search_method": str(cfg.get("SEARCH_METHOD") or ""),
                    "overlap": float(cfg.get("OVERLAP") or 0.0),
                    "option": str(cfg.get("OPTION") or ""),
                    "outdir_base": str(cfg.get("OUTDIR_BASE") or ""),
                    "aoi": cfg.get("AOI") or cfg.get("aoi") or None,
                }
                raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
                return hashlib.sha256(raw).hexdigest()

            cache_key = _cache_key(
                {
                    "BOUNDS": dl_config.get("BOUNDS"),
                    "TIME_BOUNDS": dl_config.get("TIME_BOUNDS"),
                    "COLLECTION": dl_config.get("COLLECTION"),
                    "SEARCH_METHOD": dl_config.get("SEARCH_METHOD"),
                    "OVERLAP": dl_config.get("OVERLAP"),
                    "OPTION": dl_config.get("OPTION"),
                    "OUTDIR_BASE": dl_config.get("OUTDIR_BASE"),
                    "AOI": config.get("aoi") or config.get("AOI"),
                }
            )

            cached_from: Optional[Job] = None
            try:
                candidates = (
                    self.db_session.query(Job)
                    .filter(Job.job_type == "sentinel_download", Job.status == JobStatus.COMPLETED)
                    .order_by(Job.completed_at.desc())
                    .limit(200)
                    .all()
                )
                for cand in candidates:
                    md = cand.job_metadata or {}
                    if md.get("cache_key") != cache_key:
                        continue
                    files = md.get("downloaded_files") or []
                    if not isinstance(files, list) or not files:
                        continue
                    # Only reuse if all files still exist
                    if any(not Path(str(p)).exists() for p in files):
                        continue
                    cached_from = cand
                    break
            except Exception:
                cached_from = None

            if cached_from is not None:
                prev_md = cached_from.job_metadata or {}
                prev_files = prev_md.get("downloaded_files") or []
                prev_cfg = dict(cached_from.config or {}) if isinstance(cached_from.config, dict) else dict(config or {})
                out_base = str(prev_md.get("outdir_base") or dl_config.get("OUTDIR_BASE") or settings.SENTINEL_DOWNLOADS_DIR)
                try:
                    self._assert_step1_s1_geotiffs(
                        collections=dl_config.get("COLLECTION") or collection,
                        outdir_base=out_base,
                        step1_cfg=prev_cfg,
                        logger=std_logger,
                    )
                except RuntimeError as e:
                    std_logger.warning(
                        f"Step 1 cache hit rejected for job {cached_from.id}: {e}"
                    )
                    cached_from = None

            if cached_from is not None:
                prev_md = cached_from.job_metadata or {}
                prev_files = prev_md.get("downloaded_files") or []
                std_logger.info(
                    f"Step 1 cache hit: reusing job {cached_from.id} ({len(prev_files)} files). cache_key={cache_key}"
                )
                job.status = JobStatus.COMPLETED
                job.completed_at = datetime.utcnow()
                job.job_metadata = self._with_resolution_metadata({
                    "collection": collection,
                    "collections": list(prev_md.get("collections") or []),
                    "type": "unified_cache",
                    "cache_key": cache_key,
                    "cache_hit": True,
                    "cached_from_job_id": int(cached_from.id),
                    "outdir_base": prev_md.get("outdir_base"),
                    "results_by_collection": prev_md.get("results_by_collection"),
                    "granules_found": prev_md.get("granules_found", 0),
                    "files_downloaded": prev_md.get("files_downloaded", len(prev_files)),
                    "downloaded_files": prev_files,
                    "downloaded_filenames": [Path(str(p)).name for p in prev_files],
                }, config)
                self.db_session.commit()
                return

            result = download_collections(
                bounds=dl_config["BOUNDS"],
                time_bounds=dl_config.get("TIME_BOUNDS"),
                collection=dl_config["COLLECTION"],
                outdir_base=dl_config["OUTDIR_BASE"],
                option=dl_config.get("OPTION", "fetch"),
                search_method=dl_config.get("SEARCH_METHOD", "intersect"),
                overlap=dl_config.get("OVERLAP", 10.0),
                skip_existing=bool(
                    dl_config.get("SKIP_EXISTING", dl_config.get("skip_existing", True))
                ),
                logger=std_logger,
                db_session=self.db_session,
                job_id=int(job.id),
                parallel_collections=settings.STEP1_DOWNLOAD_WORKERS,
            )

            cols_uc = self._normalize_collections_uc(dl_config.get("COLLECTION") or collection)
            step1_cfg_snapshot = dict(job.config or {})
            if int(result.files_downloaded or 0) == 0 and cols_uc:
                has_disk_outputs = self._step1_outputs_present_on_disk(
                    collections=dl_config.get("COLLECTION") or collection,
                    outdir_base=str(result.outdir_base),
                    step1_cfg=step1_cfg_snapshot,
                )
                if not has_disk_outputs and not (result.downloaded_files or []):
                    raise RuntimeError(
                        f"Step 1 found no downloadable products for collection={cols_uc} "
                        f"in {dl_config.get('TIME_BOUNDS')}. "
                        "S1/S2: use CDSE OData catalog (S1_S2_USE_CDSE_CATALOG=true) and set "
                        "CDSE_USERNAME/CDSE_PASSWORD for download.dataspace.copernicus.eu. "
                        "Optional: COPERNICUS_USERNAME/COPERNICUS_PASSWORD for catalogue.copernicus.gov.au (SARA). "
                        "HLS: verify NASA Earthdata ~/.netrc and LP DAAC access."
                    )

            self._assert_step1_s1_geotiffs(
                collections=dl_config.get("COLLECTION") or collection,
                outdir_base=str(result.outdir_base),
                step1_cfg=dict(job.config or {}),
                logger=std_logger,
            )

            std_logger.info(f"Completed unified download job {job.id}")
            job.status = JobStatus.COMPLETED
            job.completed_at = datetime.utcnow()
            path_summary = self._summarize_download_paths(list(result.downloaded_files or []))
            job.job_metadata = self._with_resolution_metadata({
                "collection": collection,
                "collections": list(result.collections),
                "type": "unified",
                "cache_key": cache_key,
                "cache_hit": False,
                "outdir_base": result.outdir_base,
                "results_by_collection": result.results_by_collection,
                "granules_found": result.granules_found,
                "files_downloaded": result.files_downloaded,
                **path_summary,
            }, config)
            # Commit terminal status before artifact bookkeeping so the pipeline waiter
            # (and UI) do not stay "running" while thousands of files are stat'd/inserted.
            self.db_session.commit()
            if std_logger:
                std_logger.info(
                    f"Sentinel download job {job.id} marked completed "
                    f"(files_downloaded={result.files_downloaded}, "
                    f"paths_stored={len(path_summary.get('downloaded_files') or [])})"
                )

            # Best-effort: record downloaded files as pipeline artifacts (pipeline_id may be unknown here).
            try:
                self._record_artifacts(
                    pipeline_id=None,
                    job_id=int(job.id),
                    step_type="sentinel_download",
                    paths=list(result.downloaded_files or []),
                    artifact_type="file",
                    extra={"outdir_base": result.outdir_base, "collections": list(result.collections or [])},
                )
            except Exception:
                pass

            # Optional Step 1b: process existing Sentinel zips once download completes.
            opt = str(dl_config.get("OPTION") or "").lower().strip()
            auto_process = config.get("AUTO_PROCESS")
            if auto_process is None:
                auto_process = config.get("auto_process", True)
            if opt == "download" and bool(auto_process):
                post_process_job_ids: Dict[str, int] = {}
                for col in ("S1", "S2"):
                    c_info = result.results_by_collection.get(col) if isinstance(result.results_by_collection, dict) else None
                    c_entries = list((c_info or {}).get("downloaded_entries") or [])
                    if not c_entries:
                        continue
                    process_config = {
                        "BOUNDS": dl_config["BOUNDS"],
                        "TIME_BOUNDS": dl_config.get("TIME_BOUNDS"),
                        "COLLECTION": col,
                        "OPTION": "process",
                        "OUTDIR_BASE": dl_config["OUTDIR_BASE"],
                        "PROCESS_ENTRIES": c_entries,
                    }
                    process_job = self.create_job("sentinel_process", process_config, pipeline_id=job.pipeline_id)
                    try:
                        self.execute_sentinel_process(process_job, process_config)
                        post_process_job_ids[col] = int(process_job.id)
                    except Exception:
                        pass
                if post_process_job_ids:
                    job.job_metadata = {**(job.job_metadata or {}), "post_process_job_ids": post_process_job_ids}
            
        except Exception as e:
            job.status = JobStatus.FAILED
            job.error_message = str(e)
            job.completed_at = datetime.utcnow()
            if std_logger:
                std_logger.error(f"Failed Sentinel download job {job.id}: {e}", exc_info=True)
            else:
                print(f"Failed Sentinel download job {job.id}: {e}")
        finally:
            self.db_session.commit()

    def execute_sentinel_process(self, job: Job, config: Dict[str, Any]):
        """Process existing Sentinel zip files (post-download Step 1b)."""
        self._refresh_env()
        job.status = JobStatus.RUNNING
        job.started_at = datetime.utcnow()
        self.db_session.commit()

        std_logger = None

        try:
            std_logger, _compat_logger = setup_logging(
                self.db_session,
                "sentinel_toolkit",
                job.id,
                settings.LOG_LEVEL
            )

            bounds = config.get("BOUNDS") or config.get("bounds")
            if not bounds:
                raise ValueError("BOUNDS must be provided for processing")

            time_bounds = config.get("TIME_BOUNDS") or config.get("time_bounds")
            outdir_base = config.get("OUTDIR_BASE") or str(Path(settings.SENTINEL_DOWNLOADS_DIR))
            process_entries = config.get("PROCESS_ENTRIES") or config.get("process_entries") or []

            from app.services.hls_download import download_collections

            collection = str(config.get("COLLECTION") or config.get("collection") or "S1").upper()
            if collection not in ("S1", "S2"):
                raise ValueError(f"sentinel_process supports only S1/S2, got: {collection}")

            result = download_collections(
                bounds=bounds,
                time_bounds=time_bounds,
                collection=collection,
                outdir_base=str(outdir_base),
                option="process",
                skip_existing=bool(
                    config.get("SKIP_EXISTING", config.get("skip_existing", True))
                ),
                logger=std_logger,
                db_session=self.db_session,
                job_id=int(job.id),
                process_entries=process_entries,
            )

            job.status = JobStatus.COMPLETED
            job.completed_at = datetime.utcnow()
            job.job_metadata = {
                "collection": collection,
                "type": "process_only",
                "outdir_base": result.outdir_base,
                "results_by_collection": result.results_by_collection,
                "files_processed": result.files_downloaded,
                "processed_files": result.downloaded_files,
            }
            std_logger.info(f"Completed Sentinel process job {job.id}")

        except Exception as e:
            job.status = JobStatus.FAILED
            job.error_message = str(e)
            job.completed_at = datetime.utcnow()
            if std_logger:
                std_logger.error(f"Failed Sentinel process job {job.id}: {e}", exc_info=True)
            else:
                print(f"Failed Sentinel process job {job.id}: {e}")
        finally:
            self.db_session.commit()
    
    def _verify_sentinel_downloads(self, config: Dict[str, Any], workdir: str, logger) -> Dict[str, Any]:
        """
        Verify that all expected Sentinel images have been downloaded and processed.
        
        Args:
            config: Sentinel download configuration
            workdir: Working directory where downloads are stored
            logger: Logger instance
            
        Returns:
            Dictionary with verification results:
            {
                "success": bool,
                "summary": str,
                "expected_count": int,
                "downloaded_count": int,
                "processed_count": int,
                "missing_files": List[str],
                "error": str (if failed)
            }
        """
        try:
            years = config.get("YEARS") or config.get("years") or []
            months = config.get("MONTHS") or config.get("months") or []
            collection = config.get("COLLECTION") or config.get("collection", "s1")
            
            workdir_path = Path(workdir)
            total_expected = 0
            total_downloaded = 0
            total_processed = 0
            missing_files = []
            
            # Check job summary files to get expected counts
            for year in years:
                job_summary_file = workdir_path / f"job_summary_{year}.csv"
                expected_for_year = 0
                downloaded_for_year = 0
                processed_for_year = 0
                
                if job_summary_file.exists():
                    import pandas as pd
                    try:
                        df = pd.read_csv(job_summary_file)
                        expected_for_year = len(df)
                        total_expected += expected_for_year
                        
                        # Count downloaded files (check for .zip or .tif files)
                        for _, row in df.iterrows():
                            filename = row.get("filename", "")
                            if not filename:
                                continue
                            
                            # Check for processed .tif file
                            tif_filename = filename.replace(".zip", ".tif")
                            year_dir = workdir_path / str(year)
                            
                            if (year_dir / tif_filename).exists():
                                processed_for_year += 1
                                total_processed += 1
                            elif (year_dir / filename).exists():
                                downloaded_for_year += 1
                                total_downloaded += 1
                            else:
                                missing_files.append(f"{year}/{filename}")
                    except Exception as e:
                        logger.warning(f"Error reading job_summary_{year}.csv: {e}")
                
                # Also check directory directly for .tif files
                year_dir = workdir_path / str(year)
                if year_dir.exists():
                    tif_files = list(year_dir.glob("*.tif"))
                    processed_count = len(tif_files)
                    if processed_count > processed_for_year:
                        processed_for_year = processed_count
                        total_processed = max(total_processed, processed_for_year)
                
                logger.info(f"Year {year}: Expected={expected_for_year}, Downloaded={downloaded_for_year}, Processed={processed_for_year}")
            
            # Re-count processed files directly from directories (most reliable)
            # This ensures we have accurate count regardless of job_summary file
            total_processed = 0
            for year in years:
                year_dir = workdir_path / str(year)
                if year_dir.exists():
                    tif_files = list(year_dir.glob("*.tif"))
                    total_processed += len(tif_files)
                    logger.info(f"Year {year} directory: Found {len(tif_files)} .tif files")
            
            # Determine success criteria
            # STRICT: Only mark as completed if processed files exist
            success = True
            summary_parts = []
            
            if total_processed == 0:
                # No processed files found - this is a failure
                success = False
                summary_parts.append("No processed images (.tif files) found in output directory")
                result = {
                    "success": False,
                    "summary": "; ".join(summary_parts),
                    "expected_count": total_expected,
                    "downloaded_count": total_downloaded,
                    "processed_count": 0,
                    "missing_files": missing_files[:10],
                    "error": "No processed images found in output directory",
                    "strict": True
                }
                return result
            
            # We have some processed files
            if total_expected > 0:
                # We have expected count from job summary
                if total_processed < total_expected:
                    # Some files missing, but we have some - warn but don't fail
                    success = True  # Still mark as completed if we have files
                    summary_parts.append(f"Processed {total_processed}/{total_expected} expected files")
                    logger.warning(f"Some files may be missing: {total_processed}/{total_expected} processed")
                else:
                    summary_parts.append(f"All {total_processed} expected files processed")
            else:
                # No job summary, but we found files - that's good
                summary_parts.append(f"Found {total_processed} processed files")
            
            summary = "; ".join(summary_parts) if summary_parts else f"Found {total_processed} processed files"
            
            result = {
                "success": True,
                "summary": summary,
                "expected_count": total_expected,
                "downloaded_count": total_downloaded,
                "processed_count": total_processed,
                "missing_files": missing_files[:10] if missing_files else [],
            }
            
            return result
            
        except Exception as e:
            logger.error(f"Error during download verification: {e}", exc_info=True)
            return {
                "success": False,
                "summary": f"Verification error: {str(e)}",
                "error": str(e),
                "expected_count": 0,
                "downloaded_count": 0,
                "processed_count": 0,
                "missing_files": [],
                "strict": False
            }
    
    def execute_rice_training(self, job: Job, config: Dict[str, Any]):
        """Execute rice mapper training"""
        self._refresh_env()
        job.status = JobStatus.RUNNING
        job.started_at = datetime.utcnow()
        config = self._resolve_step_config(job=job, step_type="rice_training", config=config or {})
        self._normalize_rice_job_pin_aliases(config)
        job.config = dict(config)
        self.db_session.commit()
        
        std_logger = None
        
        try:
            std_logger, _compat_logger = setup_logging(
                self.db_session,
                "rice_mapper",
                job.id,
                settings.LOG_LEVEL
            )
            
            # Set environment variables
            env_vars = config.get("env", {})
            for key, value in env_vars.items():
                os.environ[key] = str(value)
            
            # Import and run training
            std_logger.info(f"Starting rice training job {job.id}")
            
            from app.services.rice_mapper_lib import RiceTrainingService, RiceMapperRunConfig
            from app.services.rice_mapper_lib.models.model_signature import (
                build_training_signature,
                compute_model_key,
                keyed_model_path,
            )
            from app.services.rice_mapper_lib.models.paths import RiceMapperPaths

            aoi = config.get("aoi", "Tabanan")
            if isinstance(aoi, list):
                aoi = str(aoi[0]).strip() if aoi else "Tabanan"
            elif isinstance(aoi, str) and "," in aoi:
                aoi = aoi.split(",")[0].strip() or "Tabanan"
            elif not aoi:
                aoi = "Tabanan"

            step2_job = self._resolve_related_job(
                current_job=job,
                explicit_job_id=config.get("step2_job_id")
                or config.get("rs_preprocessing_job_id")
                or config.get("STEP2_JOB_ID"),
                job_type="rs_preprocessing",
            )
            rs_sub = self._rs_preprocessing_config_subset(step2_job)
            step2_year_train = self._year_from_step2_subset(rs_sub)
            step1_ref_train = config.get("step1_job_id") or config.get("STEP1_JOB_ID")
            step1_job_train = self._resolve_related_job(
                current_job=job, explicit_job_id=step1_ref_train, job_type="sentinel_download"
            )
            step1_cfg_train = (
                dict(step1_job_train.config or {})
                if (step1_job_train and isinstance(step1_job_train.config, dict))
                else {}
            )
            pinned_year_train = self._pinned_year_from_step1_config(step1_cfg_train) if step1_cfg_train else None
            data_year, data_year_source = self._resolve_optical_feature_year(
                config=config,
                pinned_year=pinned_year_train,
                step2_year=step2_year_train,
            )
            if std_logger:
                std_logger.info(
                    f"[rice_mapper] training data_year={data_year} (source={data_year_source})"
                )
            label_col = str(config.get("label_col") or config_store.get_str("TRAIN_LABEL_COL", "label"))
            extra = config.get("training_signature_extra")
            if not isinstance(extra, dict):
                extra = {}
            sig = build_training_signature(
                aoi_names=[str(aoi).strip()],
                data_year=int(data_year),
                rs_preprocessing_config=rs_sub or None,
                label_col=label_col,
                extra=extra if extra else None,
            )
            model_key = compute_model_key(sig)
            _paths = RiceMapperPaths(base_dir=str(Path(settings.BALI_BASE_DIR)), aoi_names=[aoi])
            keyed_str = str(keyed_model_path(_paths.results_dir, _paths.aoi_slug, model_key))
            if std_logger:
                std_logger.info(
                    f"[rice_mapper] training model_key={model_key} keyed_path={keyed_str} "
                    f"(step2_job={getattr(step2_job, 'id', None)})"
                )

            svc = RiceTrainingService(logger=std_logger)
            run_cfg = RiceMapperRunConfig(
                bali_base_dir=str(Path(settings.BALI_BASE_DIR)),
                aoi=str(aoi),
                extra_env={k: str(v) for k, v in (env_vars or {}).items()},
                training_signature=sig,
                model_key=model_key,
            )
            out = svc.run(cfg=run_cfg)

            job.status = JobStatus.COMPLETED
            job.completed_at = datetime.utcnow()
            job.job_metadata = self._with_resolution_metadata(
                {
                    "aoi": aoi,
                    "model_path": out.get("model_path"),
                    "model_key": out.get("model_key", model_key),
                    "training_signature": out.get("training_signature", sig),
                    "keyed_model_path": keyed_str,
                    "outputs": out,
                },
                config,
            )
            std_logger.info(f"Completed rice training job {job.id}")
            mp = out.get("model_path")
            if mp:
                try:
                    self._record_artifacts(
                        pipeline_id=job.pipeline_id,
                        job_id=int(job.id),
                        step_type="rice_training",
                        paths=[str(mp)],
                        artifact_type="file",
                        extra={"model_key": out.get("model_key", model_key)},
                    )
                except Exception:
                    pass
            
        except Exception as e:
            job.status = JobStatus.FAILED
            job.error_message = str(e)
            job.completed_at = datetime.utcnow()
            if std_logger:
                std_logger.error(f"Failed rice training job {job.id}: {e}")
            else:
                print(f"Failed rice training job {job.id}: {e}")
        finally:
            self.db_session.commit()
    
    def execute_rice_inference(self, job: Job, config: Dict[str, Any]):
        """Execute rice mapper inference"""
        self._refresh_env()
        job.status = JobStatus.RUNNING
        job.started_at = datetime.utcnow()
        config = self._resolve_step_config(job=job, step_type="rice_inference", config=config or {})
        self._normalize_rice_job_pin_aliases(config)
        job.config = dict(config)
        self.db_session.commit()
        
        std_logger = None
        
        try:
            std_logger, _compat_logger = setup_logging(
                self.db_session,
                "rice_mapper",
                job.id,
                settings.LOG_LEVEL
            )
            
            # Set environment variables
            env_vars = config.get("env", {})
            for key, value in env_vars.items():
                os.environ[key] = str(value)
            
            from app.services.rice_mapper_lib import RiceInferenceService, RiceMapperRunConfig

            steps = list(config.get("steps", []) or [])
            if not steps and config_store.get_bool("AUTO_INFERENCE_DEFAULT_STEPS", True):
                aoi_auto = (
                    config.get("aoi")
                    or config.get("AOI")
                    or os.environ.get("BALI_AOI_NAMES", "Tabanan").split(",")[0].strip()
                    or "Tabanan"
                )
                num_slices_auto = int(config.get("num_slices", config_store.get_int("BALI_NUM_SLICES", 90)))
                include_lswi_cog = bool(
                    config.get(
                        "include_valid_values_lswi_cog",
                        config_store.get_bool("INCLUDE_VALID_VALUES_LSWI_COG", True),
                    )
                )
                steps = [
                    {"name": "merge_year_ndvi", "type": "merge_year", "config": {"aoi": aoi_auto, "index": "NDVI"}},
                    {"name": "count_valid_ndvi", "type": "count_valid", "config": {"aoi": aoi_auto, "index": "NDVI"}},
                    {"name": "create_valid_values_cog_ndvi", "type": "create_valid_values_cog", "config": {"aoi": aoi_auto, "index": "NDVI"}},
                    {
                        "name": "prep_inference",
                        "type": "prep_inference",
                        "config": {
                            "aoi": aoi_auto,
                            "run_dem": True,
                            "run_ndvi": True,
                            "run_lswi": True,
                            "run_ndvi_script": False,
                            "run_lswi_script": False,
                        },
                    },
                    {"name": "reproject_s1", "type": "reproject_s1", "config": {"aoi": aoi_auto}},
                    {"name": "extract_vv_vh", "type": "extract_vv_vh", "config": {"aoi": aoi_auto}},
                    {"name": "prepare_pairs", "type": "prepare_pairs", "config": {"aoi": aoi_auto, "skip_if_exists": True}},
                    {"name": "run_pairs", "type": "run_pairs", "config": {"aoi": aoi_auto, "skip_if_exists": True}},
                    {"name": "build_id_slices", "type": "build_id_slices", "config": {"aoi": aoi_auto, "num_slices": int(num_slices_auto), "skip_if_exists": True}},
                    {"name": "run_timeseries_array", "type": "run_timeseries_array", "config": {"aoi": aoi_auto, "num_slices": int(num_slices_auto)}},
                    {"name": "run_inference_array", "type": "run_inference_array", "config": {"aoi": aoi_auto, "num_slices": int(num_slices_auto), "auto_train_if_missing": True}},
                    {"name": "merge_inference_to_tif", "type": "merge_inference_to_tif", "config": {"aoi": aoi_auto, "variant_tag": "xgb"}},
                ]
                if include_lswi_cog:
                    steps[1:1] = [{"name": "merge_year_lswi", "type": "merge_year", "config": {"aoi": aoi_auto, "index": "LSWI"}}]
                    steps[3:3] = [{"name": "count_valid_lswi", "type": "count_valid", "config": {"aoi": aoi_auto, "index": "LSWI"}}]
                    steps[5:5] = [{"name": "create_valid_values_cog_lswi", "type": "create_valid_values_cog", "config": {"aoi": aoi_auto, "index": "LSWI"}}]

            force_optical_prep = bool(
                config.get(
                    "force_optical_prep",
                    config_store.get_bool("FORCE_OPTICAL_PREP", False),
                )
            )
            if force_optical_prep and steps:
                aoi_force = (
                    config.get("aoi")
                    or config.get("AOI")
                    or os.environ.get("BALI_AOI_NAMES", "Tabanan").split(",")[0].strip()
                    or "Tabanan"
                )
                include_lswi_cog = bool(
                    config.get(
                        "include_valid_values_lswi_cog",
                        config_store.get_bool("INCLUDE_VALID_VALUES_LSWI_COG", True),
                    )
                )

                def _has_step(step_type: str, index_name: str) -> bool:
                    st = str(step_type).strip()
                    idx = str(index_name).strip().upper()
                    for s in steps:
                        if not isinstance(s, dict):
                            continue
                        cur_type = str(s.get("type") or s.get("name") or "").strip()
                        if cur_type != st:
                            continue
                        scfg = s.get("config") if isinstance(s.get("config"), dict) else {}
                        cur_idx = str(scfg.get("index", "NDVI")).strip().upper()
                        if cur_idx == idx:
                            return True
                    return False

                prepend: List[Dict[str, Any]] = []
                if not _has_step("merge_year", "NDVI"):
                    prepend.append({"name": "merge_year_ndvi", "type": "merge_year", "config": {"aoi": aoi_force, "index": "NDVI"}})
                if not _has_step("count_valid", "NDVI"):
                    prepend.append({"name": "count_valid_ndvi", "type": "count_valid", "config": {"aoi": aoi_force, "index": "NDVI"}})
                if not _has_step("create_valid_values_cog", "NDVI"):
                    prepend.append(
                        {"name": "create_valid_values_cog_ndvi", "type": "create_valid_values_cog", "config": {"aoi": aoi_force, "index": "NDVI"}}
                    )

                if include_lswi_cog:
                    if not _has_step("merge_year", "LSWI"):
                        prepend.append({"name": "merge_year_lswi", "type": "merge_year", "config": {"aoi": aoi_force, "index": "LSWI"}})
                    if not _has_step("count_valid", "LSWI"):
                        prepend.append({"name": "count_valid_lswi", "type": "count_valid", "config": {"aoi": aoi_force, "index": "LSWI"}})
                    if not _has_step("create_valid_values_cog", "LSWI"):
                        prepend.append(
                            {"name": "create_valid_values_cog_lswi", "type": "create_valid_values_cog", "config": {"aoi": aoi_force, "index": "LSWI"}}
                        )

                if prepend:
                    steps = [*prepend, *steps]
                    if std_logger:
                        std_logger.info(
                            f"[rice_inference] force_optical_prep enabled: prepended {len(prepend)} optical step(s)"
                        )

            # Pin Step 3 S1 input directly from Step 1 metadata/config when available.
            step1_ref = config.get("step1_job_id") or config.get("STEP1_JOB_ID")
            step1_job = self._resolve_related_job(current_job=job, explicit_job_id=step1_ref, job_type="sentinel_download")
            step1_cfg = dict(step1_job.config or {}) if (step1_job and isinstance(step1_job.config, dict)) else {}
            step1_md = dict(step1_job.job_metadata or {}) if (step1_job and isinstance(step1_job.job_metadata, dict)) else {}

            pinned_s1_input_dir: Optional[str] = None
            pinned_year: Optional[int] = None
            if step1_cfg or step1_md:
                pinned_year = self._pinned_year_from_step1_config(step1_cfg)

                results_by_collection = step1_md.get("results_by_collection")
                s1_meta = None
                if isinstance(results_by_collection, dict):
                    s1_meta = results_by_collection.get("S1") or results_by_collection.get("s1")
                if isinstance(s1_meta, dict) and s1_meta.get("outdir"):
                    pinned_s1_input_dir = str(s1_meta.get("outdir"))
                elif step1_md.get("outdir_base"):
                    pinned_s1_input_dir = str(Path(str(step1_md.get("outdir_base"))) / "s1")

                # Calendar year for raw S1 GeoTIFF subfolders (.../s1/<YEAR>/). Override Step-1 pin when
                # downloads landed in a different year than TIME_BOUNDS max (e.g. model/NDVI use 2024, S1 in 2025).
                s1_year_raw = config.get("s1_data_year")
                s1_year: Optional[int] = int(s1_year_raw) if s1_year_raw is not None else pinned_year

                if pinned_s1_input_dir:
                    from app.services.rice_mapper_lib.models.s1_preprocess import (
                        _s1_zip_hint,
                        resolve_s1_geotiff_input_dir,
                    )

                    p = Path(pinned_s1_input_dir)
                    if p.name.isdigit():
                        p = p.parent
                    resolved, how = resolve_s1_geotiff_input_dir(p, preferred_year=s1_year)
                    if resolved is not None:
                        pinned_s1_input_dir = str(resolved)
                        if std_logger and how != f"year={s1_year}":
                            std_logger.info(
                                f"Step 3 S1 input resolved via {how}: {pinned_s1_input_dir}"
                            )
                    elif s1_year is not None:
                        # Keep canonical path for error messages when folder exists but is empty.
                        py = p / str(int(s1_year))
                        pinned_s1_input_dir = str(py if py.exists() else p)

                if std_logger and pinned_s1_input_dir:
                    ysrc = "YEARS" if self._to_int_list(step1_cfg.get("YEARS") or step1_cfg.get("years")) else (
                        "TIME_BOUNDS" if (step1_cfg.get("TIME_BOUNDS") or step1_cfg.get("time_bounds")) else "none"
                    )
                    std_logger.info(
                        f"Step 3 pinning S1 input from Step-1 job {getattr(step1_job, 'id', None)}: "
                        f"in_dir={pinned_s1_input_dir}, step1_pinned_year={pinned_year}, s1_data_year={s1_year} "
                        f"(year_source={ysrc})"
                    )

            step2_job_inf = self._resolve_related_job(
                current_job=job,
                explicit_job_id=config.get("step2_job_id")
                or config.get("rs_preprocessing_job_id")
                or config.get("STEP2_JOB_ID"),
                job_type="rs_preprocessing",
            )
            rs_sub_inf = self._rs_preprocessing_config_subset(step2_job_inf)
            step2_year = self._year_from_step2_subset(rs_sub_inf)

            # NDVI/LSWI feature + mosaic year. Prefer pipeline/Step-2/Step-1 over global DATA_YEAR.
            feature_year, feature_year_source = self._resolve_optical_feature_year(
                config=config,
                pinned_year=pinned_year,
                step2_year=step2_year,
            )
            if std_logger:
                std_logger.info(
                    f"Step 3 optical/feature year={feature_year} "
                    f"(source={feature_year_source}, step1_pinned_year={pinned_year}, step2_year={step2_year})"
                )
            if bool(config.get("sync_step1_year_to_data_year_env", False)):
                if pinned_year is not None and "DATA_YEAR" not in os.environ:
                    os.environ["DATA_YEAR"] = str(int(pinned_year))

            from app.services.rice_mapper_lib.models.model_signature import (
                build_training_signature,
                compute_model_key,
                keyed_model_path,
            )
            from app.services.rice_mapper_lib.models.paths import RiceMapperPaths

            primary_aoi = self._primary_aoi_for_rice_step(config, steps)
            requires_inference_model = False
            if isinstance(steps, list):
                for step in steps:
                    if not isinstance(step, dict):
                        continue
                    stype = str(step.get("type") or step.get("name") or "").strip()
                    if stype in ("run_inference_slice", "inference", "run_inference_array"):
                        requires_inference_model = True
                        break

            use_keyed_model = bool(config.get("use_keyed_model", True))
            label_col_inf = str(config.get("label_col") or config_store.get_str("TRAIN_LABEL_COL", "label"))
            extra_inf = config.get("training_signature_extra")
            if not isinstance(extra_inf, dict):
                extra_inf = {}
            sig_inf = None
            model_key_inf: Optional[str] = None
            keyed_path_str_inf = ""
            pinned_model: Optional[str] = None
            if requires_inference_model:
                if use_keyed_model:
                    sig_inf = build_training_signature(
                        aoi_names=[primary_aoi],
                        data_year=int(feature_year),
                        rs_preprocessing_config=rs_sub_inf or None,
                        label_col=label_col_inf,
                        extra=extra_inf if extra_inf else None,
                    )
                    model_key_inf = compute_model_key(sig_inf)
                    _paths_inf = RiceMapperPaths(base_dir=str(Path(settings.BALI_BASE_DIR)), aoi_names=[primary_aoi])
                    keyed_path_str_inf = str(keyed_model_path(_paths_inf.results_dir, _paths_inf.aoi_slug, model_key_inf))
                pinned_model = self._resolve_pinned_model_for_inference(
                    job=job,
                    config=config,
                    model_key=model_key_inf,
                    keyed_path_str=keyed_path_str_inf,
                )
                if not use_keyed_model and not pinned_model:
                    configured_raw = (
                        config.get("xgb_model_path")
                        or config.get("pinned_xgb_model_path")
                        or os.environ.get("XGB_MODEL_PATH")
                        or config_store.get_str("XGB_MODEL_PATH", "")
                        or getattr(settings, "XGB_MODEL_PATH", "")
                        or (getattr(settings, "model_extra", {}) or {}).get("XGB_MODEL_PATH", "")
                    )
                    configured_resolved = os.path.expandvars(os.path.expanduser(str(configured_raw or "").strip()))
                    raise ValueError(
                        "No inference model resolved while use_keyed_model=false. "
                        "Set XGB_MODEL_PATH (or xgb_model_path in rice_inference config), "
                        "or include the training step so a model artifact is produced in this pipeline. "
                        f"configured_xgb_model_path={configured_raw!r} resolved={configured_resolved!r}"
                    )
                if std_logger:
                    if use_keyed_model:
                        std_logger.info(
                            f"Step 3 model_key={model_key_inf} keyed_path={keyed_path_str_inf} "
                            f"feature_year={feature_year} pinned_model={pinned_model} step2_job={getattr(step2_job_inf, 'id', None)}"
                        )
                    else:
                        std_logger.info(
                            f"Step 3 use_keyed_model=false feature_year={feature_year} "
                            f"pinned_model={pinned_model} step2_job={getattr(step2_job_inf, 'id', None)}"
                        )
            elif std_logger:
                std_logger.info("Step 3: no inference model resolution required for the selected step set.")

            s1_year_raw2 = config.get("s1_data_year")
            s1_step_year: Optional[int] = int(s1_year_raw2) if s1_year_raw2 is not None else pinned_year

            s1_step_types = {
                "reproject_s1",
                "reproject_s1_to_template",
                "extract_vv_vh",
                "extract_vv_vh_regrid",
            }
            needs_s1_raw = False
            if isinstance(steps, list):
                for step in steps:
                    if not isinstance(step, dict):
                        continue
                    stype = str(step.get("type") or step.get("name") or "").strip()
                    if stype in s1_step_types:
                        needs_s1_raw = True
                        break
            if needs_s1_raw:
                from app.services.rice_mapper_lib.models.s1_preprocess import (
                    _s1_zip_hint,
                    resolve_s1_geotiff_input_dir,
                )

                s1_base = Path(pinned_s1_input_dir) if pinned_s1_input_dir else (
                    Path(settings.SENTINEL_DOWNLOADS_DIR) / "s1"
                )
                if s1_base.name.isdigit():
                    s1_base = s1_base.parent
                resolved_s1, how = resolve_s1_geotiff_input_dir(s1_base, preferred_year=s1_step_year)
                if resolved_s1 is None:
                    hint = _s1_zip_hint(s1_base, preferred_year=s1_step_year)
                    raise ValueError(
                        f"No S1 GeoTIFFs for Step 3 under {s1_base} "
                        f"(requested year={s1_step_year}).{hint} "
                        "Step 1 must download and SNAP-process S1 into "
                        f"{s1_base}/<year>/*.tif before rice_inference."
                    )
                pinned_s1_input_dir = str(resolved_s1)
                if std_logger:
                    std_logger.info(
                        f"Step 3 S1 preflight OK: {len(list(resolved_s1.glob('*.tif')))} GeoTIFF(s) "
                        f"at {resolved_s1} ({how})"
                    )

            optical_year_step_types = {
                "merge_year",
                "rs_merge",
                "merge",
                "count_valid",
                "create_valid_values_cog",
                "prep_inference",
                "prep_ndvi",
                "prep_lswi",
                "run_inference_slice",
                "inference",
                "run_inference_array",
                "phenology_classification",
            }

            if isinstance(steps, list) and steps:
                for step in steps:
                    if not isinstance(step, dict):
                        continue
                    stype = str(step.get("type") or step.get("name") or "")
                    scfg = step.get("config")
                    if not isinstance(scfg, dict):
                        scfg = {}
                        step["config"] = scfg

                    if stype in ("reproject_s1", "reproject_s1_to_template"):
                        if pinned_s1_input_dir and not scfg.get("in_dir"):
                            scfg["in_dir"] = str(pinned_s1_input_dir)
                        if s1_step_year is not None and scfg.get("data_year") is None:
                            scfg["data_year"] = int(s1_step_year)

                    if stype in ("extract_vv_vh", "extract_vv_vh_regrid"):
                        if s1_step_year is not None and scfg.get("data_year") is None:
                            scfg["data_year"] = int(s1_step_year)

                    if stype in optical_year_step_types:
                        if scfg.get("data_year") is None:
                            scfg["data_year"] = int(feature_year)
                        if pinned_model and stype in ("run_inference_slice", "inference", "run_inference_array"):
                            if not scfg.get("xgb_model_path"):
                                scfg["xgb_model_path"] = pinned_model

            svc = RiceInferenceService(logger=std_logger)
            # Also pin process env so rice_mapper_lib fallbacks (DATA_YEAR) match mosaics.
            merged_env = {k: str(v) for k, v in (env_vars or {}).items()}
            merged_env.setdefault("DATA_YEAR", str(int(feature_year)))
            run_cfg = RiceMapperRunConfig(
                bali_base_dir=str(Path(settings.BALI_BASE_DIR)),
                aoi=primary_aoi,
                extra_env=merged_env,
                pinned_xgb_model_path=pinned_model,
                training_signature=sig_inf,
                model_key=model_key_inf,
            )
            out = svc.run(cfg=run_cfg, steps=list(steps) if isinstance(steps, list) else [])

            job.status = JobStatus.COMPLETED
            job.completed_at = datetime.utcnow()
            job.job_metadata = self._with_resolution_metadata(
                {
                    "steps_executed": [s.get("name") for s in (steps or [])],
                    "outputs": out,
                    "step1_job_id": int(step1_job.id) if step1_job else None,
                    "pinned_s1_input_dir": pinned_s1_input_dir,
                    "pinned_year": int(pinned_year) if pinned_year is not None else None,
                    "s1_data_year": int(s1_step_year) if s1_step_year is not None else None,
                    "feature_year": int(feature_year),
                    "feature_year_source": feature_year_source,
                    "step2_year": int(step2_year) if step2_year is not None else None,
                    "use_keyed_model": use_keyed_model,
                    "primary_aoi": primary_aoi,
                    "model_key": model_key_inf,
                    "training_signature": sig_inf,
                    "pinned_xgb_model_path": pinned_model,
                    "keyed_model_path": keyed_path_str_inf or None,
                },
                config,
            )
            std_logger.info(f"Completed rice inference job {job.id}")
                
            # Record final inference GeoTIFF outputs as artifacts
            try:
                out_paths = list(out.get("outputs") or [])
                self._record_artifacts(
                    pipeline_id=None,
                    job_id=int(job.id),
                    step_type="rice_inference",
                    paths=[str(p) for p in out_paths],
                    artifact_type="file",
                    extra={"base_dir": str(Path(settings.BALI_BASE_DIR))},
                )
            except Exception:
                pass
            
        except Exception as e:
            job.status = JobStatus.FAILED
            job.error_message = str(e)
            job.completed_at = datetime.utcnow()
            if std_logger:
                std_logger.error(f"Failed rice inference job {job.id}: {e}")
            else:
                print(f"Failed rice inference job {job.id}: {e}")
        finally:
            self.db_session.commit()
    
    def execute_rs_preprocessing(self, job: Job, config: Dict[str, Any]):
        """Execute remote sensing preprocessing (mosaicking, indices, merging)"""
        self._refresh_env()
        job.status = JobStatus.RUNNING
        job.started_at = datetime.utcnow()
        config = self._resolve_step_config(job=job, step_type="rs_preprocessing", config=config or {})
        job.config = dict(config)
        self.db_session.commit()
        
        std_logger = None
        
        try:
            std_logger, _compat_logger = setup_logging(
                self.db_session,
                "rs_preprocessing",
                job.id,
                settings.LOG_LEVEL
            )
            
            # CRITICAL: Disable OpenCL BEFORE adding to sys.path or importing anything
            # This must happen before any GeoStack/GDAL/OpenCV imports to prevent OpenCL initialization errors
            
            # Always disable OpenCV OpenCL first (prevents "Cannot initialise OpenCL" errors)
            os.environ.setdefault("OPENCV_OPENCL_RUNTIME", "disabled")
            os.environ.setdefault("OPENCV_OPENCL_DEVICE", "disabled")
            
            # Disable GDAL/GeoStack OpenCL unless explicitly enabled
            cpl_opencl = str(config_store.get_str("CPL_OPENCL", "")).upper()
            if "CPL_OPENCL" not in os.environ or cpl_opencl == "NO":
                enable_gpu = config_store.get_bool("ENABLE_GPU", False)
                if not enable_gpu:
                    # Disable OpenCL to prevent initialization errors
                    os.environ["CPL_OPENCL"] = "NO"
                    os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
                    # Additional OpenCL disable flags for GeoStack
                    os.environ.setdefault("OPENCL_DEVICE", "OFF")
                    os.environ.setdefault("OPENCL_DRIVER", "OFF")
            
            # Set environment variables
            env_vars = config.get("env", {})
            for key, value in env_vars.items():
                os.environ[key] = str(value)
            
            # Ensure OpenCL is still disabled after setting env vars (in case env vars override it)
            # Re-check and enforce OpenCV OpenCL disable
            os.environ.setdefault("OPENCV_OPENCL_RUNTIME", "disabled")
            os.environ.setdefault("OPENCV_OPENCL_DEVICE", "disabled")
            
            cpl_opencl2 = str(config_store.get_str("CPL_OPENCL", "")).upper()
            if cpl_opencl2 != "NO":
                enable_gpu = config_store.get_bool("ENABLE_GPU", False)
                if not enable_gpu:
                    os.environ["CPL_OPENCL"] = "NO"
                    os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
                    os.environ.setdefault("OPENCL_DEVICE", "OFF")
                    os.environ.setdefault("OPENCL_DRIVER", "OFF")
            
            std_logger.info(f"Starting RS preprocessing job {job.id}")

            # Get preprocessing steps from config
            hls_preprocessing_enabled = bool(config.get("hls_preprocessing_enabled", True))
            s2_l2a_ndvi_enabled = bool(config.get("s2_l2a_ndvi_enabled", False))

            raw_steps = config.get("steps", ["mosaic", "indices", "merge"])
            if isinstance(raw_steps, list):
                steps = [str(s).strip() for s in raw_steps if str(s).strip()]
            else:
                steps = [str(raw_steps).strip()] if str(raw_steps).strip() else []
            if not hls_preprocessing_enabled:
                _hls_only = {"mosaic", "indices", "merge", "count_valid"}
                steps = [s for s in steps if s.lower() not in _hls_only]
                std_logger.info(
                    "[rs_preprocessing] HLS S30/L30 preprocessing disabled: stripped mosaic/indices/merge/count_valid steps."
                )

            year = config.get("year", 2024)
            sensor = config.get("sensor", "sentinel30")  # or "landsat30"
            workdir = config.get(
                "workdir",
                str(Path(settings.BALI_BASE_DIR) / "intermediary"),
            )
            frequency = config.get("frequency", 30)
            overlap = config.get("overlap", False)
            # Allow single index ("NDVI") or multiple (["NDVI","LSWI"]) for downstream merge/count_valid.
            index = config.get("index", "NDVI")

            def _normalize_collections(raw: Any) -> List[str]:
                if raw is None:
                    return []
                if isinstance(raw, str):
                    s = raw.strip()
                    if not s:
                        return []
                    if s.startswith("[") and s.endswith("]"):
                        try:
                            loaded = json.loads(s)
                            raw = loaded
                        except Exception:
                            pass
                    if isinstance(raw, str):
                        return [p.strip() for p in raw.split(",") if p.strip()]
                if isinstance(raw, (list, tuple, set)):
                    out: List[str] = []
                    for item in raw:
                        if item is None:
                            continue
                        if isinstance(item, str) and "," in item:
                            out.extend([p.strip() for p in item.split(",") if p.strip()])
                        else:
                            out.append(str(item).strip())
                    return [c for c in out if c]
                return [str(raw).strip()]

            # Normalize workdir: UI historically sent "data" (relative). Canonical Step-2
            # workdir is BALI_BASE_DIR/intermediary so mosaics/S30/L30/ndvi land there.
            if workdir:
                w = str(workdir).strip()
                if w in ("data", "./data", "intermediary", "./intermediary"):
                    w = str(Path(settings.BALI_BASE_DIR) / "intermediary")
                elif w.rstrip("/") in (
                    str(Path(settings.BALI_BASE_DIR)).rstrip("/"),
                    "/app/data",
                ):
                    # Legacy absolute base → nest under intermediary/
                    w = str(Path(w) / "intermediary")
                elif not Path(w).is_absolute():
                    # Interpret other relative paths as relative to /app (container WORKDIR)
                    w = str((Path("/app") / w).resolve())
                workdir = w
                Path(workdir).mkdir(parents=True, exist_ok=True)

            os.environ["workdir"] = str(workdir)
            # Many rs-mapper scripts also look at DATA_DIR/BALI_BASE_DIR
            os.environ["DATA_DIR"] = str(workdir)
            os.environ["BALI_BASE_DIR"] = str(workdir)

            # Optional one-off migration: legacy merged layout -> year-subfolder layout.
            # Safe to run repeatedly; no-op when legacy files are absent.
            auto_migrate_legacy = bool(
                config.get(
                    "auto_migrate_legacy_merged",
                    config_store.get_bool("AUTO_MIGRATE_LEGACY_MERGED", True),
                )
            )
            if auto_migrate_legacy:
                try:
                    import subprocess
                    import sys

                    migrate_script = Path(settings.BASE_DIR) / "scripts" / "migrate_legacy_merged_layout.py"
                    if migrate_script.exists():
                        cmd = [
                            sys.executable,
                            str(migrate_script),
                            "--base-dir",
                            str(workdir),
                            "--outdir",
                            str(config.get("outdir", "mosaic_imageries")),
                            "--frequency",
                            str(int(frequency)),
                        ]
                        if bool(overlap):
                            cmd.append("--overlap")
                        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
                        if proc.returncode == 0 and proc.stdout.strip():
                            std_logger.info(f"[rs_preprocessing] legacy merged migration: {proc.stdout.strip()}")
                        elif proc.returncode != 0:
                            std_logger.warning(
                                "[rs_preprocessing] legacy merged migration non-zero "
                                f"(rc={proc.returncode}): {(proc.stderr or proc.stdout or '').strip()}"
                            )
                except Exception as e:
                    std_logger.warning(f"[rs_preprocessing] legacy merged migration skipped: {e}")

            std_logger.info(f"Preprocessing config: year={year}, sensor={sensor}, workdir={workdir}")
                
            # -----------------------------------------------------------------
            # HLS inputs:
            # Step 1 stores HLS tiles under: <SENTINEL_DOWNLOADS_DIR>/hls/<YYYY>/*.tif (flat).
            # Step 2 reads directly from that canonical location (no staging into <workdir>/S30/<YYYYDDD>).
            # -----------------------------------------------------------------
            step1_job_id = (
                config.get("step1_job_id")
                or config.get("STEP1_JOB_ID")
                or config.get("step1_pipeline_id")
                or config.get("STEP1_PIPELINE_ID")
            )
            sentinel_base = None
            results_by_collection = None
            step1_config: Dict[str, Any] = {}
            step1_job = self._resolve_sentinel_download_for_rs_preprocessing(
                current_job=job,
                explicit_job_id=step1_job_id,
            )
            if step1_job:
                step1_config = step1_job.config or {}
                if step1_job.job_metadata:
                    sentinel_base = step1_job.job_metadata.get("outdir_base")
                    results_by_collection = step1_job.job_metadata.get("results_by_collection")
                std_logger.info(
                    f"[rs_preprocessing] Step-1 context: sentinel_download job_id={step1_job.id} "
                    f"pipeline_id={step1_job.pipeline_id} explicit_ref={step1_job_id!r}"
                )
                tb_dbg = step1_config.get("TIME_BOUNDS") or step1_config.get("time_bounds")
                if tb_dbg:
                    std_logger.info(f"[rs_preprocessing] Step-1 persisted TIME_BOUNDS: {tb_dbg}")

            # Derive year from Step-1 DB records: use the years that Step-1
            # actually downloaded rather than the pipeline input (which may
            # default to the current year if omitted).
            if step1_config:
                step1_years = step1_config.get("YEARS") or step1_config.get("years")
                ys_int = self._to_int_list(step1_years if isinstance(step1_years, (list, tuple)) else [])
                if ys_int:
                    # Match folder pinning: max calendar year in the download window (not [0], which
                    # breaks multi-year lists and diverges from Step 1 logs).
                    derived_year = max(ys_int)
                    if int(year) != derived_year:
                        std_logger.info(
                            f"Overriding year={year} with year={derived_year} from Step-1 job "
                            f"{step1_job.id if step1_job else step1_job_id} "
                            f"(resolved_step1_years={sorted(set(ys_int))})"
                        )
                        year = derived_year
                if not (step1_config.get("TIME_BOUNDS") or step1_config.get("time_bounds")):
                    ys = self._to_int_list(step1_config.get("YEARS") or step1_config.get("years"))
                    ms = self._to_int_list(step1_config.get("MONTHS") or step1_config.get("months"))
                    if ys and ms:
                        ys = sorted(ys)
                        ms = sorted(ms)
                        last_d = monthrange(int(ys[-1]), int(ms[-1]))[1]
                        tb_derived = [
                            f"{int(ys[0]):04d}-{int(ms[0]):02d}-01 00:00:00",
                            f"{int(ys[-1]):04d}-{int(ms[-1]):02d}-{last_d:02d} 23:59:59",
                        ]
                        step1_config["TIME_BOUNDS"] = tb_derived
                        std_logger.info(
                            f"[rs_preprocessing] derived Step-1 TIME_BOUNDS from YEARS/MONTHS "
                            f"(only when missing in Step-1 job.config): {tb_derived}"
                        )
                # Also pull collections from Step-1 if not explicitly configured
                step1_cols = step1_config.get("COLLECTION") or step1_config.get("collection")
                if step1_cols and not config.get("collection") and not config.get("collections"):
                    config["collections"] = step1_cols

            if not sentinel_base:
                sentinel_base = str(Path(settings.SENTINEL_DOWNLOADS_DIR))

            # Normalize sentinel_base to an absolute, container-friendly path.
            sb = str(sentinel_base).strip()
            if sb and not Path(sb).is_absolute():
                sb = str((Path("/app") / sb).resolve())

            # HLS input roots: Step 1 stores under /sentinel_downloads/{hlss30,hlsl30,eco}/<year>/...
            # Prefer exact outdirs from Step 1 job metadata; fall back to canonical defaults.
            selected_collections = _normalize_collections(config.get("collection") or config.get("collections"))
            selected_collections_uc = [c.upper() for c in selected_collections if str(c).strip()]
            hls_collection_set = {"HLSS30", "HLSL30", "ECO_L2T_STARS"}
            hls_selected = [c for c in selected_collections_uc if c in hls_collection_set]
            non_hls_selected = [c for c in selected_collections_uc if c not in hls_collection_set]
            if not selected_collections_uc:
                hls_selected = ["HLSS30", "HLSL30", "ECO_L2T_STARS"]
            if not hls_preprocessing_enabled:
                hls_selected = []

            # Legacy SNAP/COG "process" parity for S2 — skip when using L2A BOA NDVI pipeline.
            if "S2" in non_hls_selected and not s2_l2a_ndvi_enabled:
                try:
                    from app.services.hls_download import download_collections

                    step1_tb = step1_config.get("TIME_BOUNDS") or step1_config.get("time_bounds")
                    step1_bounds = step1_config.get("BOUNDS") or step1_config.get("bounds") or config.get("bounds")
                    s2_entries = None
                    if isinstance(results_by_collection, dict):
                        s2_info = results_by_collection.get("S2") or results_by_collection.get("s2")
                        if isinstance(s2_info, dict):
                            s2_entries = list(s2_info.get("downloaded_entries") or [])

                    if step1_tb and step1_bounds:
                        std_logger.info("[rs_preprocessing] S2 selected: running sentinel_toolkit S2 process parity step.")
                        s2_process_result = download_collections(
                            bounds=step1_bounds,
                            time_bounds=step1_tb,
                            collection="S2",
                            outdir_base=str(sb),
                            option="process",
                            skip_existing=bool(config.get("skip_existing", True)),
                            logger=std_logger,
                            db_session=self.db_session,
                            job_id=int(job.id),
                            process_entries={"S2": s2_entries} if s2_entries else None,
                        )
                        std_logger.info(
                            f"[rs_preprocessing] S2 process parity completed: files={int(s2_process_result.files_downloaded)}"
                        )
                    else:
                        std_logger.warning(
                            "[rs_preprocessing] S2 selected but missing bounds/time_bounds for process parity step; skipping S2 process."
                        )
                except Exception as e:
                    std_logger.warning(f"[rs_preprocessing] S2 process parity step failed/skipped: {e}")

            hls_input_dirs: List[str] = []
            if isinstance(results_by_collection, dict) and hls_selected:
                for k, v in results_by_collection.items():
                    k_uc = str(k).upper()
                    if k_uc in hls_selected and isinstance(v, dict) and v.get("outdir"):
                        hls_input_dirs.append(str(v.get("outdir")))
            if not hls_input_dirs and hls_selected:
                dir_map = {"HLSS30": "hlss30", "HLSL30": "hlsl30", "ECO_L2T_STARS": "eco"}
                for col in hls_selected:
                    dname = dir_map.get(col)
                    if dname:
                        hls_input_dirs.append(str(Path(sb) / dname))

            # S1 input roots (for pixel extraction)
            s1_input_dirs: List[str] = []
            if isinstance(results_by_collection, dict):
                s1_meta = results_by_collection.get("S1") or results_by_collection.get("s1")
                if isinstance(s1_meta, dict) and s1_meta.get("outdir"):
                    s1_input_dirs.append(str(s1_meta.get("outdir")))
            if not s1_input_dirs:
                s1_input_dirs = [str(Path(sb) / "s1")]

            # Repair / normalize S1 GeoTIFFs in Step-2 (rs_preprocessing). SNAP exports
            # often carry Photometric/ExtraSamples tag quirks that make gdalinfo look fine
            # while GDAL warp/COG conversion fails on internal tiles.
            repair_s1_geotiff = bool(
                config.get(
                    "repair_s1_geotiff",
                    config_store.get_bool("RS_PREPROCESS_REPAIR_S1_GEOTIFF", True),
                )
            )
            normalize_s1_cog = bool(
                config.get(
                    "normalize_s1_cog",
                    config_store.get_bool("RS_PREPROCESS_NORMALIZE_S1_COG", True),
                )
            )
            force_s1_cog = bool(
                config.get(
                    "force_s1_cog",
                    config_store.get_bool("RS_PREPROCESS_FORCE_S1_COG", False),
                )
            )
            if s1_input_dirs and (repair_s1_geotiff or normalize_s1_cog):
                try:
                    from app.services.rs_mapper_lib.s1_validate import (
                        repair_snap_s1_geotiff_inplace,
                        validate_s1_geotiff_readable,
                    )
                    from app.services.sentinel_toolkit_lib.common import convert_to_COG
                    from app.services.sentinel_toolkit_lib.validate_cloud_optimized_geotiff import validate

                    s1_total = 0
                    s1_repaired = 0
                    s1_repair_failed = 0
                    s1_converted = 0
                    s1_failed = 0
                    s1_skipped_unreadable = 0
                    for root in s1_input_dirs:
                        year_dir = Path(str(root)) / str(int(year))
                        if not year_dir.exists():
                            continue
                        tifs = sorted([*year_dir.glob("*.tif"), *year_dir.glob("*.TIF")])
                        for tif in tifs:
                            s1_total += 1
                            readable, unread_reason = validate_s1_geotiff_readable(tif)
                            if not readable:
                                s1_skipped_unreadable += 1
                                std_logger.warning(
                                    "[rs_preprocessing] S1 preprocess skipped unreadable file: "
                                    f"{tif} ({unread_reason})"
                                )
                                continue
                            if repair_s1_geotiff:
                                ok_repair, repair_err = repair_snap_s1_geotiff_inplace(tif)
                                if ok_repair:
                                    s1_repaired += 1
                                else:
                                    s1_repair_failed += 1
                                    std_logger.warning(
                                        "[rs_preprocessing] S1 SNAP repair failed: "
                                        f"{tif} ({repair_err})"
                                    )
                                    continue
                            if not normalize_s1_cog:
                                continue
                            needs_convert = force_s1_cog
                            pre_errors = []
                            if not needs_convert:
                                try:
                                    errors, _ = validate(str(tif))
                                    pre_errors = list(errors or [])
                                    needs_convert = bool(errors)
                                except Exception as ve:
                                    pre_errors = [f"validate_exception:{ve}"]
                                    needs_convert = True
                            if not needs_convert:
                                continue
                            ok = bool(convert_to_COG(str(tif)))
                            if ok:
                                s1_converted += 1
                            else:
                                s1_failed += 1
                                post_errors = []
                                try:
                                    errors2, _ = validate(str(tif))
                                    post_errors = list(errors2 or [])
                                except Exception as ve2:
                                    post_errors = [f"validate_exception:{ve2}"]
                                pre_msg = "; ".join([str(x) for x in pre_errors[:3]]) if pre_errors else "none"
                                post_msg = "; ".join([str(x) for x in post_errors[:3]]) if post_errors else "none"
                                std_logger.warning(
                                    "[rs_preprocessing] S1 COG normalize failed: "
                                    f"{tif} (pre_validate={pre_msg}; post_validate={post_msg})"
                                )
                    std_logger.info(
                        "[rs_preprocessing] S1 preprocess summary: "
                        f"total={s1_total} repaired={s1_repaired} repair_failed={s1_repair_failed} "
                        f"converted={s1_converted} cog_failed={s1_failed} "
                        f"skipped_unreadable={s1_skipped_unreadable} "
                        f"year={int(year)} repair={repair_s1_geotiff} cog={normalize_s1_cog} "
                        f"force_cog={force_s1_cog}"
                    )
                except Exception as e:
                    std_logger.warning(f"[rs_preprocessing] S1 preprocess step failed/skipped: {e}")

            # Pick a year dir to validate presence
            hls_year_dirs = [Path(d) / str(int(year)) for d in hls_input_dirs]

            # If Step 2 is asked to run mosaicking (or anything downstream) but Step 1 didn't download HLS,
            # fail early with a clear message. (S2 downloads live under <sentinel_base>/s2/... and are not
            # consumed by rs_mapper_lib yet.)
            requested_steps = list(steps) if isinstance(steps, list) else [str(steps)]
            needs_hls = any(s in ("mosaic", "indices", "merge", "count_valid") for s in requested_steps)
            if needs_hls and hls_selected:
                def _detect_hls_years(dirs: List[str]) -> List[int]:
                    years_found: List[int] = []
                    for root in dirs:
                        p = Path(str(root))
                        if not p.exists():
                            continue
                        for yd in p.iterdir():
                            if not yd.is_dir() or not yd.name.isdigit():
                                continue
                            if any(yd.glob("HLS.*.tif")):
                                years_found.append(int(yd.name))
                    return sorted(set(years_found))

                has_any_hls = any(d.exists() and any(d.glob("HLS.*.tif")) for d in hls_year_dirs)
                if not has_any_hls:
                    available_years = _detect_hls_years(hls_input_dirs)
                    if available_years and int(year) not in available_years:
                        chosen_year = max(available_years)
                        std_logger.warning(
                            f"No HLS data found for year={int(year)}. "
                            f"Available HLS years: {available_years}. "
                            f"Using year={chosen_year}."
                        )
                        year = int(chosen_year)
                        hls_year_dirs = [Path(d) / str(int(year)) for d in hls_input_dirs]
                        has_any_hls = any(d.exists() and any(d.glob("HLS.*.tif")) for d in hls_year_dirs)
                if not has_any_hls:
                    raise RuntimeError(
                        f"Step 2 requires HLS inputs for collections {hls_selected}, but none were found under: "
                        f"{[str(d) for d in hls_year_dirs]}. Step 1 outputs are under {sb}. "
                        "Select an HLS collection (HLSS30/HLSL30/ECO_L2T_STARS) for Step 1, or extend Step 2 to handle S1/S2."
                    )
            elif needs_hls and not hls_selected:
                std_logger.warning(
                    f"Step 2 requested HLS-only steps {requested_steps}, but selected collections were {selected_collections_uc or ['<none>']}. "
                    "Proceeding without HLS inputs."
                )

            from app.services.rs_mapper_lib import RSPreprocessor, RSPreprocessConfig

            def _normalize_text_list(v: Any) -> List[str]:
                if v is None:
                    return []
                if isinstance(v, str):
                    s = v.strip()
                    if not s:
                        return []
                    if "," in s:
                        return [p.strip() for p in s.split(",") if p.strip()]
                    return [s]
                if isinstance(v, (list, tuple, set)):
                    out: List[str] = []
                    for item in v:
                        out.extend(_normalize_text_list(item))
                    return out
                return [str(v).strip()]

            _aoi_norm = _normalize_text_list(config.get("aoi") or config.get("AOI"))
            _aoi_for_rs = _aoi_norm if _aoi_norm else None

            pre = RSPreprocessor(logger=std_logger)
            rs_cfg = RSPreprocessConfig(
                workdir=str(workdir),
                hls_input_dirs=hls_input_dirs,
                year=int(year),
                sensor=str(sensor),
                frequency=int(frequency),
                overlap=bool(overlap),
                index=index,
                outdir=str(config.get("outdir", "mosaic_imageries")),
                steps=list(steps) if isinstance(steps, list) else None,
                s1_input_dirs=s1_input_dirs,
                aoi_names=_aoi_for_rs,
                template_tif=config.get("template_tif"),
                district_shp=config.get("district_shp"),
                district_field=str(config.get("district_field") or "district"),
                clip_mosaic_to_aoi=bool(config.get("clip_mosaic_to_aoi", True)),
            )
            skip_if_exists = bool(config.get("skip_if_exists", True))

            def _create_valid_values_cog_from_step2(*, indexes: List[str]) -> Dict[str, Any]:
                """
                Step-2 optical completion:
                valid_values_<INDEX>_<YEAR>.tif -> valid_values_<INDEX>_<YEAR>_COG.tif
                and copy into ndvi/ or lswi/ paths consumed by Step-3 prep.
                """
                created: Dict[str, Any] = {}
                base_data = Path(str(workdir))
                day_dir = (
                    base_data / "mosaic_imageries" / "overlap" / f"{int(frequency) * 2}day"
                    if bool(overlap)
                    else base_data / "mosaic_imageries" / f"{int(frequency)}day"
                )
                legacy_overlap_dir = base_data / "mosaic_imageries" / f"overlap_{int(frequency) * 2}day"

                for idx in [str(x).strip().upper() for x in (indexes or []) if str(x).strip()]:
                    src = day_dir / f"valid_values_{idx}_{int(year)}.tif"
                    if bool(overlap) and (not src.exists()) and legacy_overlap_dir.exists():
                        src = legacy_overlap_dir / f"valid_values_{idx}_{int(year)}.tif"
                    if not src.exists():
                        created[idx] = {"skipped": True, "reason": f"missing_source:{src}"}
                        continue

                    out_cog = day_dir / f"valid_values_{idx}_{int(year)}_COG.tif"
                    if out_cog.exists() and out_cog.stat().st_mtime >= src.stat().st_mtime:
                        created[idx] = {"skipped": True, "out_cog": str(out_cog), "reason": "up_to_date"}
                    else:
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
                                str(src),
                                str(out_cog),
                            ],
                            check=True,
                        )
                        created[idx] = {"out_cog": str(out_cog), "source": str(src)}

                    # Keep Step-3 prep default paths satisfied.
                    if idx == "NDVI":
                        dst = base_data / "ndvi" / f"valid_values_NDVI_{int(year)}_COG.tif"
                    elif idx == "LSWI":
                        dst = base_data / "lswi" / f"valid_values_LSWI_{int(year)}_COG.tif"
                    else:
                        dst = None
                    if dst is not None:
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(out_cog, dst)
                        created[idx]["copied_to"] = str(dst)
                return created

            min_count_valid_files = int(
                config.get(
                    "min_count_valid_files",
                    config_store.get_int("RS_PREPROCESS_MIN_COUNT_VALID_FILES", 2),
                )
            )

            def _required_outputs_exist_for_reuse(*, steps_req: List[str], indexes_req: List[str]) -> tuple[bool, str]:
                """
                Guard skip_if_exists reuse with required on-disk outputs for requested steps.
                Prevents reusing stale jobs when outputs were deleted.
                """
                steps_uc = {str(s).strip().lower() for s in (steps_req or []) if str(s).strip()}
                idxs = [str(x).strip().upper() for x in (indexes_req or []) if str(x).strip()] or ["NDVI"]
                base_data = Path(str(workdir))

                # merge step must leave enough merged rasters per requested index.
                if "merge" in steps_uc:
                    for idx in idxs:
                        if bool(overlap):
                            ref_dir = base_data / "mosaic_imageries" / "overlap" / f"{int(frequency) * 2}day" / f"{int(year)}"
                            legacy_dir = base_data / "mosaic_imageries" / f"overlap_{int(frequency) * 2}day"
                        else:
                            ref_dir = base_data / "mosaic_imageries" / f"{int(frequency)}day" / f"{int(year)}"
                            legacy_dir = base_data / "mosaic_imageries" / f"{int(frequency)}day"
                        merged_ref = list(ref_dir.glob(f"merged_{idx}_{int(year)}_doy*.tif"))
                        merged_legacy = list(legacy_dir.glob(f"merged_{idx}_{int(year)}_doy*.tif"))
                        merged_total = len(merged_ref) + len([p for p in merged_legacy if p not in set(merged_ref)])
                        if merged_total < min_count_valid_files:
                            return False, f"missing_merge:{idx}"

                # count_valid step must leave valid_values stack per requested index.
                if "count_valid" in steps_uc:
                    for idx in idxs:
                        if bool(overlap):
                            day_dir = base_data / "mosaic_imageries" / "overlap" / f"{int(frequency) * 2}day"
                            legacy_day_dir = base_data / "mosaic_imageries" / f"overlap_{int(frequency) * 2}day"
                        else:
                            day_dir = base_data / "mosaic_imageries" / f"{int(frequency)}day"
                            legacy_day_dir = day_dir
                        valid_values = day_dir / f"valid_values_{idx}_{int(year)}.tif"
                        valid_values_legacy = legacy_day_dir / f"valid_values_{idx}_{int(year)}.tif"
                        if (not valid_values.exists()) and (not valid_values_legacy.exists()):
                            return False, f"missing_count_valid:{idx}"

                return True, "ok"

            if skip_if_exists:
                normalized_steps = [str(s).strip() for s in (steps or []) if str(s).strip()]
                normalized_index = _normalize_text_list(index) or ["NDVI"]
                normalized_aoi = _normalize_text_list(config.get("aoi") or config.get("AOI"))
                skip_cache_key = {
                    "workdir": str(workdir),
                    "year": int(year),
                    "sensor": str(sensor),
                    "frequency": int(frequency),
                    "overlap": bool(overlap),
                    "steps": normalized_steps,
                    "index": [x.upper() for x in normalized_index],
                    "hls_input_dirs": sorted([str(p) for p in (hls_input_dirs or [])]),
                    "s1_input_dirs": sorted([str(p) for p in (s1_input_dirs or [])]),
                    "aoi": normalized_aoi,
                    "hls_preprocessing_enabled": hls_preprocessing_enabled,
                    "s2_l2a_ndvi_enabled": s2_l2a_ndvi_enabled,
                }

                candidates = (
                    self.db_session.query(Job)
                    .filter(
                        Job.job_type == "rs_preprocessing",
                        Job.status == JobStatus.COMPLETED,
                        Job.id != int(job.id),
                    )
                    .order_by(Job.completed_at.desc())
                    .limit(50)
                    .all()
                )
                for prev in candidates:
                    prev_md = prev.job_metadata if isinstance(prev.job_metadata, dict) else {}
                    prev_cfg = prev.config if isinstance(prev.config, dict) else {}
                    prev_cache_key = prev_md.get("skip_cache_key")
                    if not isinstance(prev_cache_key, dict):
                        prev_inputs = prev_md.get("inputs") if isinstance(prev_md.get("inputs"), dict) else {}
                        prev_cache_key = {
                            "workdir": str(prev_cfg.get("workdir") or workdir),
                            "year": int(prev_md.get("year") or prev_cfg.get("year") or year),
                            "sensor": str(prev_md.get("sensor") or prev_cfg.get("sensor") or sensor),
                            "frequency": int(prev_cfg.get("frequency", frequency)),
                            "overlap": bool(prev_cfg.get("overlap", overlap)),
                            "steps": [str(s).strip() for s in (_normalize_text_list(prev_cfg.get("steps")) or prev_md.get("steps_executed") or []) if str(s).strip()],
                            "index": [x.upper() for x in (_normalize_text_list(prev_cfg.get("index")) or ["NDVI"])],
                            "hls_input_dirs": sorted([str(p) for p in (_normalize_text_list(prev_inputs.get("hls_input_dirs")) or hls_input_dirs)]),
                            "s1_input_dirs": sorted([str(p) for p in (_normalize_text_list(prev_inputs.get("s1_input_dirs")) or s1_input_dirs)]),
                            "aoi": _normalize_text_list(prev_cfg.get("aoi") or prev_cfg.get("AOI")),
                            "hls_preprocessing_enabled": bool(prev_cfg.get("hls_preprocessing_enabled", True)),
                            "s2_l2a_ndvi_enabled": bool(prev_cfg.get("s2_l2a_ndvi_enabled", False)),
                        }
                    if prev_cache_key != skip_cache_key:
                        continue
                    prev_outputs = prev_md.get("outputs")
                    prev_paths = self._collect_path_strings(prev_outputs)
                    existing_paths = [p for p in prev_paths if Path(p).exists()]
                    if prev_paths and not existing_paths:
                        continue
                    ok_reuse, reuse_reason = _required_outputs_exist_for_reuse(
                        steps_req=normalized_steps,
                        indexes_req=[x.upper() for x in normalized_index],
                    )
                    if not ok_reuse:
                        std_logger.info(
                            f"RS preprocessing skip_if_exists=true: previous job {prev.id} matched config "
                            f"but required outputs are missing ({reuse_reason}); recomputing."
                        )
                        continue

                    std_logger.info(
                        f"RS preprocessing skip_if_exists=true: reusing outputs from job {prev.id} for matching params"
                    )
                    auto_cog = bool(
                        config.get(
                            "auto_create_valid_values_cog",
                            config_store.get_bool("AUTO_STEP2_CREATE_VALID_VALUES_COG", True),
                        )
                    )
                    if auto_cog:
                        idxs = [x.upper() for x in (_normalize_text_list(index) or ["NDVI"])]
                        cog_result = _create_valid_values_cog_from_step2(indexes=idxs)
                        std_logger.info(f"[rs_preprocessing] step2 create_valid_values_cog: {cog_result}")
                    job.status = JobStatus.COMPLETED
                    job.completed_at = datetime.utcnow()
                    job.job_metadata = self._with_resolution_metadata({
                        "skipped": True,
                        "skip_reason": "existing_outputs_matched",
                        "reused_from_job_id": int(prev.id),
                        "steps_executed": [],
                        "year": year,
                        "sensor": sensor,
                        "outputs": prev_outputs,
                        "skip_cache_key": skip_cache_key,
                        "inputs": {
                            "step1_job_id": int(step1_job_id) if step1_job_id else None,
                            "sentinel_downloads_base": sb,
                            "hls_input_dirs": hls_input_dirs,
                            "hls_year_dirs": [str(d) for d in hls_year_dirs],
                            "s1_input_dirs": s1_input_dirs,
                            "selected_collections": selected_collections_uc,
                            "hls_collections": hls_selected,
                            "non_hls_collections": non_hls_selected,
                        },
                    }, config)
                    return
            outputs = pre.run(cfg=rs_cfg)

            s2_l2a_outputs: Dict[str, Any] = {}
            if s2_l2a_ndvi_enabled:
                if "S2" not in non_hls_selected:
                    std_logger.warning(
                        "[rs_preprocessing] s2_l2a_ndvi_enabled=true but Step-1 collection did not include S2; "
                        "enable Sentinel-2 (S2) under Collection and re-run Step 1."
                    )
                else:
                    s2_year_dir = Path(sb) / "s2" / str(int(year))
                    if not s2_year_dir.is_dir():
                        std_logger.warning(
                            f"[rs_preprocessing] S2 L2A NDVI: expected downloads under {s2_year_dir}; skipping."
                        )
                    else:
                        import tempfile

                        import geopandas as gpd

                        from app.services.sentinel_toolkit_lib.sentinel_pre_processing import (
                            composite_all_methods,
                            process_local_parallel,
                            sanitize_slug,
                        )

                        district_shp = Path(
                            str(
                                config.get("district_shp")
                                or config_store.get_str(
                                    "BALI_SUBPROV_SHP",
                                    str(Path(workdir) / "boundaries" / "administrative" / "district.shp"),
                                )
                            )
                        )
                        district_field = str(
                            config.get("district_field")
                            or config_store.get_str("BALI_SUBPROV_FIELD", "district")
                        )
                        tpl_raw = config.get("s2_l2a_template_tif")
                        if tpl_raw:
                            template_tif: Optional[str] = str(tpl_raw)
                        else:
                            tpl_guess = Path(workdir) / "boundaries" / "bali_10m_template.tif"
                            template_tif = str(tpl_guess) if tpl_guess.is_file() else None

                        workers = max(
                            1,
                            int(
                                config.get(
                                    "s2_l2a_ndvi_workers",
                                    config_store.get_int("S2_L2A_NDVI_WORKERS", 2),
                                )
                            ),
                        )
                        use_strict = bool(config.get("s2_l2a_strict_scl", True))
                        cloud_dil = int(config.get("s2_l2a_cloud_dilation_px", 1))
                        aoi_list: List[str] = list(_aoi_for_rs) if _aoi_for_rs else []
                        if not aoi_list:
                            _fallback_aoi = config_store.get_str("BALI_AOI_NAMES", "Tabanan").split(",")[0].strip()
                            aoi_list = [_fallback_aoi or "Tabanan"]

                        out_root = Path(workdir) / "s2_l2a_ndvi" / str(int(year))
                        out_root.mkdir(parents=True, exist_ok=True)

                        if not district_shp.is_file():
                            std_logger.warning(
                                f"[rs_preprocessing] S2 L2A NDVI: district shapefile not found at {district_shp}"
                            )
                        else:
                            tmpdir = tempfile.mkdtemp(prefix="s2_l2a_aoi_")
                            try:
                                per_aoi: List[Dict[str, Any]] = []
                                for one_aoi in aoi_list:
                                    gdf = gpd.read_file(district_shp)
                                    sub = gdf[
                                        gdf[district_field].astype(str).str.strip().str.lower()
                                        == str(one_aoi).strip().lower()
                                    ]
                                    if sub.empty:
                                        std_logger.warning(
                                            f"[rs_preprocessing] S2 L2A NDVI: no feature for AOI={one_aoi!r} in {district_shp}"
                                        )
                                        continue
                                    aoi_geo = Path(tmpdir) / f"{sanitize_slug(one_aoi)}.geojson"
                                    sub.to_file(aoi_geo, driver="GeoJSON")
                                    slug = sanitize_slug(one_aoi)
                                    aoi_out = out_root / slug
                                    aoi_out.mkdir(parents=True, exist_ok=True)
                                    std_logger.info(
                                        f"[rs_preprocessing] S2 L2A BOA NDVI: scenes for AOI={one_aoi} -> {aoi_out}"
                                    )
                                    scene_res = process_local_parallel(
                                        input_dir=str(s2_year_dir),
                                        output_dir=str(aoi_out),
                                        aoi_path=str(aoi_geo),
                                        aoi_name=one_aoi,
                                        template_tif=template_tif,
                                        use_strict_scl=use_strict,
                                        cloud_dilation_px=cloud_dil,
                                        workers=workers,
                                        overwrite=bool(config.get("s2_l2a_overwrite", False)),
                                    )
                                    comp_dir = aoi_out / "composites"
                                    comp_dir.mkdir(parents=True, exist_ok=True)
                                    comp_res = composite_all_methods(
                                        ndvi_dir=str(aoi_out / "scenes"),
                                        output_dir=str(comp_dir),
                                        aoi_name=one_aoi,
                                        year=int(year),
                                    )
                                    stack_res: Dict[str, Any] = {}
                                    try:
                                        from app.services.sentinel_toolkit_lib.s2_optical_timeseries import (
                                            build_valid_values_stacks_from_scenes,
                                            copy_stacks_to_prep_cog_paths,
                                        )

                                        stack_res = build_valid_values_stacks_from_scenes(
                                            scenes_dir=aoi_out / "scenes",
                                            aoi_slug=slug,
                                            year=int(year),
                                            output_dir=aoi_out,
                                        )
                                        if stack_res.get("ok"):
                                            ndvi_cog = Path(workdir) / "ndvi" / f"valid_values_NDVI_{int(year)}_COG.tif"
                                            lswi_cog = Path(workdir) / "lswi" / f"valid_values_LSWI_{int(year)}_COG.tif"
                                            copy_stacks_to_prep_cog_paths(
                                                ndvi_stack=stack_res["ndvi"]["output"],
                                                lswi_stack=stack_res["lswi"]["output"],
                                                ndvi_cog_dest=ndvi_cog,
                                                lswi_cog_dest=lswi_cog,
                                            )
                                            stack_res["copied_to"] = {
                                                "ndvi_cog": str(ndvi_cog),
                                                "lswi_cog": str(lswi_cog),
                                            }
                                            std_logger.info(
                                                "[rs_preprocessing] S2 L2A optical stacks: ndvi_bands=%s lswi_bands=%s",
                                                stack_res.get("ndvi", {}).get("band_count"),
                                                stack_res.get("lswi", {}).get("band_count"),
                                            )
                                        else:
                                            std_logger.warning(
                                                "[rs_preprocessing] S2 L2A stack build incomplete: %s",
                                                stack_res,
                                            )
                                    except Exception as stack_exc:
                                        std_logger.warning(
                                            "[rs_preprocessing] S2 L2A temporal stack build failed: %s",
                                            stack_exc,
                                        )
                                    per_aoi.append(
                                        {
                                            "aoi": one_aoi,
                                            "scenes": scene_res,
                                            "composites": comp_res,
                                            "temporal_stacks": stack_res,
                                            "output_base": str(aoi_out),
                                        }
                                    )
                                s2_l2a_outputs = {
                                    "per_aoi": per_aoi,
                                    "s2_input_dir": str(s2_year_dir),
                                }
                                std_logger.info(
                                    f"[rs_preprocessing] S2 L2A BOA NDVI finished: {len(per_aoi)} AOI(s)"
                                )
                            finally:
                                shutil.rmtree(tmpdir, ignore_errors=True)

            if s2_l2a_outputs:
                out_wrap: Dict[str, Any] = dict(outputs) if isinstance(outputs, dict) else {}
                inner_out = dict(out_wrap.get("outputs") or {})
                inner_out["s2_l2a_ndvi"] = s2_l2a_outputs
                out_wrap["outputs"] = inner_out
                outputs = out_wrap

            auto_cog = bool(
                config.get(
                    "auto_create_valid_values_cog",
                    config_store.get_bool("AUTO_STEP2_CREATE_VALID_VALUES_COG", True),
                )
            )
            step2_cog_outputs: Dict[str, Any] = {}
            if auto_cog:
                idxs = [x.upper() for x in (_normalize_text_list(index) or ["NDVI"])]
                step2_cog_outputs = _create_valid_values_cog_from_step2(indexes=idxs)
                std_logger.info(f"[rs_preprocessing] step2 create_valid_values_cog: {step2_cog_outputs}")

            # Validate Step-2 optical outputs so Step-3 doesn't fail later with all-NaN NDVI/LSWI.
            require_valid_values = bool(
                config.get(
                    "require_valid_values_quality",
                    config_store.get_bool("RS_PREPROCESS_REQUIRE_VALID_VALUES_QUALITY", True),
                )
            )
            def _raster_has_any_finite(path_str: str) -> bool:
                try:
                    import numpy as np
                    import rasterio
                    p = Path(str(path_str))
                    if not p.exists():
                        return False
                    with rasterio.open(p) as ds:
                        for bidx in range(1, int(ds.count) + 1):
                            for _, window in ds.block_windows(bidx):
                                arr = ds.read(bidx, window=window)
                                valid = np.isfinite(arr)
                                if ds.nodata is not None:
                                    valid = valid & (arr != ds.nodata)
                                if bool(valid.any()):
                                    return True
                    return False
                except Exception:
                    return False

            steps_lower = {str(s).strip().lower() for s in (steps or []) if str(s).strip()}
            if require_valid_values and "count_valid" in steps_lower:
                cv_out = ((outputs or {}).get("outputs") or {}).get("count_valid")
                cv_map: Dict[str, Any]
                if isinstance(cv_out, dict) and "out_valid_values" in cv_out:
                    idx_name = str((cv_out.get("index") or "NDVI")).upper()
                    cv_map = {idx_name: cv_out}
                elif isinstance(cv_out, dict):
                    cv_map = {str(k).upper(): v for k, v in cv_out.items() if isinstance(v, dict)}
                else:
                    cv_map = {}

                validation_errors: List[str] = []
                for idx_name, item in cv_map.items():
                    files_counted = int(item.get("files_counted", 0) or 0)
                    out_values = str(item.get("out_valid_values") or "").strip()
                    if files_counted < min_count_valid_files:
                        validation_errors.append(
                            f"{idx_name}: files_counted={files_counted} < min={min_count_valid_files}"
                        )
                    if not out_values or not Path(out_values).exists():
                        validation_errors.append(f"{idx_name}: missing out_valid_values file")
                        continue
                    if not _raster_has_any_finite(out_values):
                        validation_errors.append(f"{idx_name}: out_valid_values has zero finite pixels")

                if validation_errors:
                    raise RuntimeError(
                        "Step 2 produced unusable optical outputs for inference: "
                        + "; ".join(validation_errors)
                        + ". Suggested fixes: run with broader months/years for HLS, ensure HLSS30/HLSL30 inputs exist, "
                        "and verify mosaic/indices outputs are not empty before merge/count_valid."
                    )
            elif require_valid_values and "count_valid" not in steps_lower:
                std_logger.info(
                    "[rs_preprocessing] Skipping valid_values quality check (count_valid not in steps)."
                )
            std_logger.info(f"RS preprocessing outputs: {outputs}")

            job.status = JobStatus.COMPLETED
            job.completed_at = datetime.utcnow()
            job.job_metadata = self._with_resolution_metadata({
                "steps_executed": steps,
                "year": year,
                "sensor": sensor,
                "outputs": outputs,
                "outputs_step2_cog": step2_cog_outputs,
                "skip_cache_key": {
                    "workdir": str(workdir),
                    "year": int(year),
                    "sensor": str(sensor),
                    "frequency": int(frequency),
                    "overlap": bool(overlap),
                    "steps": [str(s).strip() for s in (steps or []) if str(s).strip()],
                    "index": [x.upper() for x in (_normalize_text_list(index) or ["NDVI"])],
                    "hls_input_dirs": sorted([str(p) for p in (hls_input_dirs or [])]),
                    "s1_input_dirs": sorted([str(p) for p in (s1_input_dirs or [])]),
                    "aoi": _normalize_text_list(config.get("aoi") or config.get("AOI")),
                    "hls_preprocessing_enabled": hls_preprocessing_enabled,
                    "s2_l2a_ndvi_enabled": s2_l2a_ndvi_enabled,
                },
                "inputs": {
                    "step1_job_id": int(step1_job_id) if step1_job_id else None,
                    "sentinel_downloads_base": sb,
                    "hls_input_dirs": hls_input_dirs,
                    "hls_year_dirs": [str(d) for d in hls_year_dirs],
                    "s1_input_dirs": s1_input_dirs,
                    "selected_collections": selected_collections_uc,
                    "hls_collections": hls_selected,
                    "non_hls_collections": non_hls_selected,
                },
            }, config)
            std_logger.info(f"Completed RS preprocessing job {job.id}")
                
            # Record Step 2 outputs under canonical mosaic_imageries folder
            try:
                out_paths: List[str] = []
                root = Path(str(workdir)) / "mosaic_imageries"
                # primary folder
                p1 = root / f"{int(frequency)}day"
                if p1.exists():
                    out_paths.extend([str(p) for p in sorted(p1.glob("*.tif"))])
                # overlap folder (if used)
                p2 = root / f"overlap_{int(frequency) * 2}day"
                if p2.exists():
                    out_paths.extend([str(p) for p in sorted(p2.glob("*.tif"))])
                self._record_artifacts(
                    pipeline_id=None,
                    job_id=int(job.id),
                    step_type="rs_preprocessing",
                    paths=out_paths,
                    artifact_type="file",
                    extra={"workdir": str(workdir), "frequency": int(frequency), "year": int(year)},
                )
            except Exception:
                pass
            
        except Exception as e:
            job.status = JobStatus.FAILED
            job.error_message = str(e)
            job.completed_at = datetime.utcnow()
            if std_logger:
                std_logger.error(f"Failed RS preprocessing job {job.id}: {e}")
            else:
                print(f"Failed RS preprocessing job {job.id}: {e}")
        finally:
            self.db_session.commit()
    
    def execute_geoserver_publish(self, job: Job, config: Dict[str, Any]):
        """Execute GeoServer publishing step - convert inference TIFs to GeoServer layers"""
        self._refresh_env()
        job.status = JobStatus.RUNNING
        job.started_at = datetime.utcnow()
        config = self._resolve_step_config(job=job, step_type="geoserver_publish", config=config or {})
        job.config = dict(config)
        self.db_session.commit()
        
        std_logger = None
        
        try:
            std_logger, _compat_logger = setup_logging(
                self.db_session,
                "geoserver_publish",
                job.id,
                settings.LOG_LEVEL
            )
            # Bridge detailed publish/geoserver loggers into the job DB log stream.
            # Without this, root-cause errors from publish_inference/geoserver never appear
            # in /api/jobs/{id}/logs (only the orchestrator summary does).
            try:
                pg_handlers = [
                    h for h in std_logger.handlers
                    if h.__class__.__name__ == "PostgreSQLHandler"
                ]
                for logger_name in (
                    "app.services.publish_inference",
                    "app.services.geoserver",
                ):
                    child = logging.getLogger(logger_name)
                    child.setLevel(getattr(logging, str(settings.LOG_LEVEL).upper(), logging.INFO))
                    for handler in pg_handlers:
                        if handler not in child.handlers:
                            child.addHandler(handler)
                    # Keep console visibility for container logs too.
                    for handler in std_logger.handlers:
                        if handler not in child.handlers and handler.__class__.__name__ != "PostgreSQLHandler":
                            child.addHandler(handler)
            except Exception as bridge_exc:
                std_logger.warning("Failed to bridge publish loggers into job logs: %s", bridge_exc)
            
            std_logger.info(f"Starting GeoServer publish job {job.id}")
            
            # Get configuration
            input_dir = config.get("input_dir", "results/inference")
            output_format = config.get("output_format", "postgis")  # "vector", "raster", or "postgis"
            output_dir = config.get("output_dir")
            class_value = config.get("class_value", 1)  # 1 = rice, 0 = non-rice
            pattern = config.get("pattern", "*_class_xgb.tif")
            pipeline_id = config.get("step3_job_id") or config.get("pipeline_id")
            date_str = config.get("date")
            postgis_upsert = config.get("postgis_upsert", True)
            collection = config.get("collection")
            years = config.get("years")
            months = config.get("months")
            geoserver_postgis_publish = config.get("geoserver_postgis_publish", False)
            geoserver_store_name = (
                config.get("geoserver_store_name")
                or os.environ.get("GEOSERVER_STORE_NAME")
                or settings.GEOSERVER_STORE_NAME
            )
            geoserver_table_name = config.get("geoserver_table_name")
            geoserver_schema = config.get("geoserver_schema", "public")
            geoserver_style_profile = config.get("geoserver_style_profile")

            # Pin Step 4 metadata (collection/years/months) from Step 1 job when missing.
            step1_ref = config.get("step1_job_id") or config.get("STEP1_JOB_ID")
            step1_job = self._resolve_related_job(current_job=job, explicit_job_id=step1_ref, job_type="sentinel_download")
            step1_cfg = dict(step1_job.config or {}) if (step1_job and isinstance(step1_job.config, dict)) else {}
            step1_md = dict(step1_job.job_metadata or {}) if (step1_job and isinstance(step1_job.job_metadata, dict)) else {}
            if collection is None:
                collection = step1_cfg.get("COLLECTION") or step1_cfg.get("collection") or step1_md.get("collections")
            if years is None:
                years = step1_cfg.get("YEARS") or step1_cfg.get("years")
            if months is None:
                months = step1_cfg.get("MONTHS") or step1_cfg.get("months")
            if date_str is None:
                tb = step1_cfg.get("TIME_BOUNDS") or step1_cfg.get("time_bounds")
                if isinstance(tb, (list, tuple)) and len(tb) == 2:
                    date_str = str(tb[1])[:10]
            
            # Resolve paths
            base_dir = Path(settings.DATA_BASE_DIR or settings.BALI_BASE_DIR or "data")
            input_path = base_dir / input_dir if not Path(input_dir).is_absolute() else Path(input_dir)
            
            if not input_path.exists():
                raise FileNotFoundError(f"Input directory not found: {input_path}")
            
            output_path = None
            if output_dir:
                output_path = base_dir / output_dir if not Path(output_dir).is_absolute() else Path(output_dir)
            
            std_logger.info(f"Processing inference files from: {input_path}")
            std_logger.info(f"Output format: {output_format}")
            
            # Import and run publish script
            from app.services.publish_inference import process_inference_results
            
            results = process_inference_results(
                input_dir=input_path,
                output_format=output_format,
                output_dir=output_path,
                class_value=class_value,
                pattern=pattern,
                pipeline_id=str(pipeline_id) if pipeline_id is not None else None,
                date_str=str(date_str) if date_str else None,
                postgis_upsert=bool(postgis_upsert),
                collection=str(collection) if collection is not None else None,
                years=str(years) if years is not None else None,
                months=str(months) if months is not None else None,
                geoserver_postgis_publish=bool(geoserver_postgis_publish),
                geoserver_store_name=str(geoserver_store_name) if geoserver_store_name else None,
                geoserver_table_name=str(geoserver_table_name) if geoserver_table_name else None,
                geoserver_schema=str(geoserver_schema) if geoserver_schema else "public",
                geoserver_style_profile=(
                    str(geoserver_style_profile).strip() if geoserver_style_profile is not None else None
                ),
            )
            
            processed_n = int(len(results.get("processed") or []))
            skipped_n = int(len(results.get("skipped") or []))
            failed_n = int(len(results.get("failed") or []))
            total_n = int(results.get("total") or 0)
            period_suffix = results.get("period_suffix")
            published_layers = list(results.get("published_layers") or [])
            failed_details = list(results.get("failed_details") or [])
            std_logger.info(
                "Processing complete: "
                f"processed={processed_n}, skipped={skipped_n}, failed={failed_n}, total={total_n}"
                + (f", period={str(period_suffix).lstrip('_')}" if period_suffix else "")
            )
            if published_layers:
                std_logger.info(
                    "Published layer(s): %s%s",
                    published_layers[:10],
                    "..." if len(published_layers) > 10 else "",
                )
            if skipped_n > 0:
                std_logger.warning(
                    f"Skipped {skipped_n} file(s) during publish (likely no class={class_value} pixels): "
                    f"{(results.get('skipped') or [])[:10]}{'...' if skipped_n > 10 else ''}"
                )
            if failed_n > 0:
                std_logger.warning(
                    f"Failed to process {failed_n} file(s): "
                    f"{(results.get('failed') or [])[:10]}{'...' if failed_n > 10 else ''}"
                )
                if failed_details:
                    for detail in failed_details[:10]:
                        std_logger.error(
                            "Publish failure detail: file=%s layer=%s error=%s",
                            detail.get("file"),
                            detail.get("layer"),
                            detail.get("error"),
                        )
            
            if failed_n > 0:
                job.status = JobStatus.FAILED
                first_err = None
                if failed_details:
                    first_err = str((failed_details[0] or {}).get("error") or "").strip() or None
                job.error_message = (
                    f"GeoServer publish failed for {failed_n} of {total_n} file(s)"
                    + (f": {first_err}" if first_err else "")
                )
            else:
                job.status = JobStatus.COMPLETED
                job.error_message = None
            job.completed_at = datetime.utcnow()
            job.job_metadata = self._with_resolution_metadata({
                "total": total_n,
                "processed": processed_n,
                "skipped": skipped_n,
                "failed": failed_n,
                "output_format": output_format,
                "period_suffix": period_suffix,
                "published_layers": published_layers,
                "failed_details": failed_details,
                "processed_files": list(results.get("processed") or []),
                "skipped_files": list(results.get("skipped") or []),
                "failed_files": list(results.get("failed") or []),
            }, config)
            if failed_n > 0:
                std_logger.error(f"GeoServer publish job {job.id} failed")
            else:
                std_logger.info(f"Completed GeoServer publish job {job.id}")

            # Optional: sanity cleanup after publish (for sequential steps UI)
            if bool(config.get("cleanup_raw", False)):
                try:
                    ctx = dict(config.get("cleanup_context") or {})
                    # After successful publish, reclaim all Step 1–4 intermediates;
                    # GeoServer WMS / PostGIS layers stay intact.
                    ctx["delete_downloads"] = True
                    ctx["full_intermediate_cleanup"] = True
                    self._sanity_cleanup_after_success(
                        context=ctx,
                        logger=std_logger,
                    )
                except Exception as e:
                    std_logger.warning(f"Sanity cleanup failed: {e}")
            
        except Exception as e:
            job.status = JobStatus.FAILED
            job.error_message = str(e)
            job.completed_at = datetime.utcnow()
            if std_logger:
                std_logger.error(f"Failed GeoServer publish job {job.id}: {e}")
            else:
                print(f"Failed GeoServer publish job {job.id}: {e}")
        finally:
            self.db_session.commit()

    def _sanity_cleanup_after_success(self, *, context: Dict[str, Any], logger: Any) -> Dict[str, Any]:
        """
        Delete raw/intermediate data (Steps 1–4) after a successful pipeline/publish.

        When context["delete_downloads"] is True (full pipeline / post-publish), runs a
        comprehensive purge of known intermediate directories while preserving GeoServer WMS
        and PostGIS published layers, plus boundaries/training/logs.

        Otherwise falls back to artifact-scoped deletion (legacy / partial runs).
        """
        import shutil

        delete_downloads = bool(context.get("delete_downloads", False))
        full_cleanup = bool(context.get("full_intermediate_cleanup", delete_downloads))

        if full_cleanup:
            try:
                from app.services.storage_cleanup import cleanup_pipeline_intermediates

                summary = cleanup_pipeline_intermediates(
                    db_session=self.db_session,
                    clear_db_records=True,
                )
                if logger:
                    logger.info(
                        "Sanity cleanup (full intermediates) deleted %s paths. %s",
                        summary.get("deleted_count"),
                        summary.get("message"),
                    )
                return {**summary, "delete_downloads": True, "full_intermediate_cleanup": True}
            except Exception as e:
                if logger:
                    logger.warning(f"Full intermediate cleanup failed, falling back to artifact cleanup: {e}")

        base_dir = Path(settings.BALI_BASE_DIR)
        deleted: List[str] = []
        skipped: List[str] = []
        missing: List[str] = []

        def _safe_rm(p: Path) -> None:
            try:
                rp = p.resolve()
            except Exception:
                rp = p
            # Safety: only delete under /app/data
            if not str(rp).startswith("/app/data"):
                skipped.append(str(rp))
                return
            if not rp.exists():
                return
            if rp.is_file():
                rp.unlink(missing_ok=True)
                deleted.append(str(rp))
            else:
                shutil.rmtree(rp, ignore_errors=True)
                deleted.append(str(rp))

        pipeline_id = context.get("pipeline_id")
        step1_job_id = context.get("step1_job_id")
        step2_job_id = context.get("step2_job_id")
        step3_job_id = context.get("step3_job_id")

        job_ids: List[int] = []
        for v in (step1_job_id, step2_job_id, step3_job_id):
            try:
                if v is not None:
                    job_ids.append(int(v))
            except Exception:
                pass

        # Prefer deleting recorded artifacts (PipelineArtifact).
        try:
            from app.database import PipelineArtifact, ImageryFile

            q = self.db_session.query(PipelineArtifact)
            if pipeline_id is not None:
                q = q.filter(PipelineArtifact.pipeline_id == int(pipeline_id))
            elif job_ids:
                q = q.filter(PipelineArtifact.job_id.in_(job_ids))

            artifacts = q.all()
            for a in artifacts:
                p = Path(str(a.path))
                # Skip downloads unless explicitly enabled
                if (not delete_downloads) and str(p).startswith(str(Path(settings.SENTINEL_DOWNLOADS_DIR))):
                    continue
                if not p.exists():
                    missing.append(str(p))
                    continue
                _safe_rm(p)

            # If requested, delete Step 1 downloads tracked in imagery_files (and remove DB rows).
            if delete_downloads:
                try:
                    download_job_ids = list(job_ids)
                    if pipeline_id is not None and not download_job_ids:
                        from app.database import Job as JobRow

                        download_job_ids = [
                            int(j.id)
                            for j in self.db_session.query(JobRow).filter(JobRow.pipeline_id == int(pipeline_id)).all()
                        ]
                    if download_job_ids:
                        rows = self.db_session.query(ImageryFile).filter(ImageryFile.job_id.in_(download_job_ids)).all()
                        for r in rows:
                            if r.path:
                                _safe_rm(Path(str(r.path)))
                            self.db_session.delete(r)
                        self.db_session.commit()
                except Exception:
                    self.db_session.rollback()
        except Exception:
            try:
                self.db_session.rollback()
            except Exception:
                pass

        # Backward-compatible fallback cleanup for legacy intermediate dirs (only under /app/data)
        # This helps if some steps still do not record all artifacts.
        results_dir = base_dir / "results"
        if results_dir.exists():
            for pat in ("*_infer_shards", "*_ts_12d_sg_shards", "id_slices_*", "s1_pixels_*_ds"):
                for d in results_dir.glob(pat):
                    if d.is_dir():
                        _safe_rm(d)

        if logger:
            logger.info(
                f"Sanity cleanup deleted {len(deleted)} paths. skipped_outside_base={len(skipped)} missing={len(missing)} "
                f"delete_downloads={delete_downloads}"
            )
        return {"deleted": deleted, "skipped": skipped, "missing": missing, "delete_downloads": delete_downloads}
    
    def execute_full_pipeline(self, pipeline_config: Dict[str, Any]) -> PipelineExecution:
        """Execute a full pipeline with multiple steps"""
        pipeline = PipelineExecution(
            pipeline_name=pipeline_config["name"],
            status=JobStatus.PENDING,
            steps=pipeline_config["steps"]
        )
        self.db_session.add(pipeline)
        self.db_session.commit()
        self.db_session.refresh(pipeline)
        
        try:
            pipeline.status = JobStatus.RUNNING
            pipeline.started_at = datetime.utcnow()
            self.db_session.commit()
            
            results = {}

            def _latest_pipeline_job_id(job_types: List[str]) -> Optional[int]:
                for jt in job_types:
                    try:
                        j = (
                            self.db_session.query(Job)
                            .filter(Job.pipeline_id == int(pipeline.id), Job.job_type == str(jt))
                            .order_by(Job.completed_at.desc(), Job.id.desc())
                            .first()
                        )
                        if j is not None:
                            return int(j.id)
                    except Exception:
                        continue
                return None

            for idx, step in enumerate(pipeline_config["steps"]):
                pipeline.current_step = idx
                self.db_session.commit()
                
                step_type = step.get("type")
                step_config = step.get("config", {})
                step_name = step.get("name", f"step_{idx}")
                
                if step_type == "sentinel_download":
                    job = self.create_job("sentinel_download", step_config, pipeline_id=pipeline.id)
                    self.execute_sentinel_download(job, step_config)
                    results[step_name] = {
                        "job_id": job.id, 
                        "status": job.status.value,
                        "error": job.error_message
                    }
                elif step_type == "sentinel_process":
                    job = self.create_job("sentinel_process", step_config, pipeline_id=pipeline.id)
                    self.execute_sentinel_process(job, step_config)
                    results[step_name] = {
                        "job_id": job.id,
                        "status": job.status.value,
                        "error": job.error_message,
                    }
                    
                elif step_type == "rice_training":
                    job = self.create_job("rice_training", step_config, pipeline_id=pipeline.id)
                    self.execute_rice_training(job, step_config)
                    results[step_name] = {
                        "job_id": job.id, 
                        "status": job.status.value,
                        "error": job.error_message
                    }
                    
                elif step_type == "rice_inference":
                    job = self.create_job("rice_inference", step_config, pipeline_id=pipeline.id)
                    self.execute_rice_inference(job, step_config)
                    results[step_name] = {
                        "job_id": job.id, 
                        "status": job.status.value,
                        "error": job.error_message
                    }
                    
                elif step_type == "rs_preprocessing":
                    step1_result = (
                        results.get("sentinel_download") or results.get("sentinel_process") or {}
                    )
                    step1_jid = step1_result.get("job_id") or _latest_pipeline_job_id(
                        ["sentinel_download", "sentinel_process"]
                    )
                    if step1_jid and not step_config.get("step1_job_id"):
                        step_config["step1_job_id"] = int(step1_jid)
                    job = self.create_job("rs_preprocessing", step_config, pipeline_id=pipeline.id)
                    self.execute_rs_preprocessing(job, step_config)
                    results[step_name] = {
                        "job_id": job.id, 
                        "status": job.status.value,
                        "error": job.error_message
                    }
                    
                elif step_type == "geoserver_publish":
                    job = self.create_job("geoserver_publish", step_config, pipeline_id=pipeline.id)
                    self.execute_geoserver_publish(job, step_config)
                    results[step_name] = {
                        "job_id": job.id, 
                        "status": job.status.value,
                        "error": job.error_message
                    }
                else:
                    results[step_name] = {
                        "status": "skipped",
                        "error": f"Unknown step type: {step_type}"
                    }
                
                # Check if step failed
                if results[step_name]["status"] == "failed":
                    raise Exception(f"Step {step_name} failed: {results[step_name].get('error')}")
            
            pipeline.status = JobStatus.COMPLETED
            pipeline.completed_at = datetime.utcnow()
            pipeline.results = results

            try:
                pname = str(pipeline.pipeline_name or pipeline_config.get("name") or "")
                if pname in ("master_pipeline", "master_pipeline_cron") or bool(
                    pipeline_config.get("schedule_from_this_run") or pipeline_config.get("sync_scope")
                ):
                    from app.main import on_master_pipeline_completed

                    on_master_pipeline_completed(
                        pipeline_id=int(pipeline.id),
                        pipeline_name=pname,
                        pipeline_config=dict(pipeline_config or {}),
                        completed_at=pipeline.completed_at,
                    )
            except Exception:
                pass
            
        except Exception as e:
            pipeline.status = JobStatus.FAILED
            pipeline.error_message = str(e)
            pipeline.completed_at = datetime.utcnow()
        
        finally:
            self.db_session.commit()
        
        return pipeline

    def execute_full_pipeline_existing(self, pipeline_id: int, pipeline_config: Dict[str, Any]) -> Optional[PipelineExecution]:
        """Execute a full pipeline using an existing PipelineExecution row (so UI can track it)."""
        pipeline = self.db_session.query(PipelineExecution).filter(PipelineExecution.id == pipeline_id).first()
        if not pipeline:
            return None

        self._refresh_env()

        try:
            pipeline.status = JobStatus.RUNNING
            pipeline.started_at = datetime.utcnow()
            self.db_session.commit()

            results: Dict[str, Any] = dict(pipeline.results or {})
           
            def _latest_pipeline_job_id(job_types: List[str]) -> Optional[int]:
                for jt in job_types:
                    try:
                        j = (
                            self.db_session.query(Job)
                            .filter(Job.pipeline_id == int(pipeline.id), Job.job_type == str(jt))
                            .order_by(Job.completed_at.desc(), Job.id.desc())
                            .first()
                        )
                        if j is not None:
                            return int(j.id)
                    except Exception:
                        continue
                return None

            for idx, step in enumerate(pipeline_config["steps"]):
                # Allow API-triggered cancellation to stop remaining steps.
                self.db_session.refresh(pipeline)
                if pipeline.status == JobStatus.CANCELLED:
                    pipeline.completed_at = datetime.utcnow()
                    pipeline.results = results
                    self.db_session.commit()
                    return pipeline

                pipeline.current_step = idx
                self.db_session.commit()

                step_type = step.get("type")
                step_config = step.get("config", {})
                step_name = step.get("name", f"step_{idx}")

                # Pre-create job record so UI can follow logs immediately
                job: Optional[Job] = None
                if step_type in ("sentinel_download", "sentinel_process", "rs_preprocessing", "rice_training", "rice_inference", "geoserver_publish"):
                    job = self.create_job(step_type, step_config, pipeline_id=pipeline.id)
                    results[step_name] = {"job_id": job.id, "status": job.status.value, "error": None}
                    pipeline.results = results
                    self.db_session.commit()

                # ----------------------------------------------------------
                # Propagate Step-1 outputs into Step-2 config so that
                # rs_preprocessing uses the actual year/months/paths
                # from the sentinel_download that ran, not the pipeline
                # input (which may have a stale or wrong year).
                # ----------------------------------------------------------
                if step_type == "rs_preprocessing":
                    step1_result = (
                        results.get("sentinel_download") or results.get("sentinel_process") or {}
                    )
                    step1_jid = step1_result.get("job_id") or _latest_pipeline_job_id(
                        ["sentinel_download", "sentinel_process"]
                    )
                    if step1_jid and not step_config.get("step1_job_id"):
                        step_config["step1_job_id"] = int(step1_jid)

                if step_type == "rice_training":
                    step1_result = (
                        results.get("sentinel_download") or results.get("sentinel_process") or {}
                    )
                    step2_result = results.get("rs_preprocessing") or {}
                    step1_jid = step1_result.get("job_id")
                    step2_jid = step2_result.get("job_id")
                    if step1_jid and not step_config.get("step1_job_id"):
                        step_config["step1_job_id"] = step1_jid
                    if step2_jid and not step_config.get("step2_job_id"):
                        step_config["step2_job_id"] = step2_jid
                        step_config.setdefault("rs_preprocessing_job_id", step2_jid)
                        step_config.setdefault("STEP2_JOB_ID", step2_jid)
                    self._normalize_rice_job_pin_aliases(step_config)

                if step_type == "rice_inference":
                    step1_result = (
                        results.get("sentinel_download") or results.get("sentinel_process") or {}
                    )
                    step2_result = results.get("rs_preprocessing") or {}
                    step_train_result = results.get("rice_training") or {}
                    step1_jid = step1_result.get("job_id")
                    step2_jid = step2_result.get("job_id")
                    train_jid = step_train_result.get("job_id")
                    if step1_jid and not step_config.get("step1_job_id"):
                        step_config["step1_job_id"] = step1_jid
                    if step2_jid and not step_config.get("step2_job_id"):
                        step_config["step2_job_id"] = step2_jid
                        step_config.setdefault("rs_preprocessing_job_id", step2_jid)
                        step_config.setdefault("STEP2_JOB_ID", step2_jid)
                    if train_jid and not step_config.get("training_job_id") and not step_config.get("rice_training_job_id"):
                        step_config["training_job_id"] = train_jid
                        step_config.setdefault("rice_training_job_id", train_jid)
                    self._normalize_rice_job_pin_aliases(step_config)

                if step_type == "geoserver_publish":
                    step1_result = (
                        results.get("sentinel_download") or results.get("sentinel_process") or {}
                    )
                    step2_result = results.get("rs_preprocessing") or {}
                    step3_result = results.get("rice_inference") or {}
                    step1_jid = step1_result.get("job_id")
                    step2_jid = step2_result.get("job_id")
                    step3_jid = step3_result.get("job_id")
                    if step1_jid and not step_config.get("step1_job_id"):
                        step_config["step1_job_id"] = step1_jid
                    if step2_jid and not step_config.get("step2_job_id"):
                        step_config["step2_job_id"] = step2_jid
                    if step3_jid and not step_config.get("step3_job_id"):
                        step_config["step3_job_id"] = step3_jid
                    self._normalize_rice_job_pin_aliases(step_config)

                if step_type in ("rs_preprocessing", "rice_training", "rice_inference", "geoserver_publish"):
                    step1_job = self._step1_job_from_pipeline_results(results, int(pipeline.id))
                    if step1_job is not None:
                        step_config = self._backfill_step_config_from_step1(
                            step_config,
                            step1_job,
                            step_type=str(step_type),
                        )
                        if job is not None:
                            job.config = dict(step_config)
                            self.db_session.commit()

                if step_type in ("sentinel_download", "sentinel_process", "rs_preprocessing", "rice_training", "rice_inference", "geoserver_publish"):
                    # Primary path: enqueue to dedicated RQ queue and wait for terminal status.
                    # Fallback path (if Redis/RQ unavailable): execute inline.
                    queued = False
                    try:
                        rq_job_id = self._enqueue_step_job(job=job, step_type=step_type, config=step_config)
                        queued = True
                        if isinstance(results.get(step_name), dict):
                            results[step_name]["rq_job_id"] = rq_job_id
                            results[step_name]["queue"] = self._queue_for_step(step_type)
                            pipeline.results = results
                            self.db_session.commit()
                    except Exception:
                        queued = False

                    if queued:
                        self._wait_for_job_terminal(job_id=int(job.id), pipeline=pipeline, poll_seconds=2.0)
                    else:
                        if step_type == "sentinel_download":
                            self.execute_sentinel_download(job, step_config)
                        elif step_type == "sentinel_process":
                            self.execute_sentinel_process(job, step_config)
                        elif step_type == "rs_preprocessing":
                            self.execute_rs_preprocessing(job, step_config)
                        elif step_type == "rice_training":
                            self.execute_rice_training(job, step_config)
                        elif step_type == "rice_inference":
                            self.execute_rice_inference(job, step_config)
                        elif step_type == "geoserver_publish":
                            self.execute_geoserver_publish(job, step_config)
                else:
                    results[step_name] = {"status": "skipped", "error": f"Unknown step type: {step_type}"}
                    pipeline.results = results
                    self.db_session.commit()

                # Update results with final job status if there was a job
                if job is not None:
                    self.db_session.refresh(job)
                    results[step_name] = {"job_id": job.id, "status": job.status.value, "error": job.error_message}
                    pipeline.results = results
                    self.db_session.commit()

                    # Record pipeline-scoped artifacts (now we know pipeline_id)
                    try:
                        md = job.job_metadata or {}
                        if step_type == "sentinel_download":
                            self._record_artifacts(
                                pipeline_id=int(pipeline.id),
                                job_id=int(job.id),
                                step_type="sentinel_download",
                                paths=list(md.get("downloaded_files") or []),
                                artifact_type="file",
                                extra={"outdir_base": md.get("outdir_base"), "collections": md.get("collections")},
                            )
                        elif step_type == "sentinel_process":
                            self._record_artifacts(
                                pipeline_id=int(pipeline.id),
                                job_id=int(job.id),
                                step_type="sentinel_process",
                                paths=list(md.get("processed_files") or []),
                                artifact_type="file",
                                extra={"outdir_base": md.get("outdir_base")},
                            )
                        elif step_type == "rs_preprocessing":
                            # scan canonical folder (fast)
                            w = str(step_config.get("workdir") or settings.BALI_BASE_DIR)
                            if w in ("data", "./data"):
                                w = str(Path(settings.BALI_BASE_DIR))
                            root = Path(w) / "mosaic_imageries"
                            freq = int(step_config.get("frequency") or 30)
                            out_paths: List[str] = []
                            for d in (root / f"{freq}day", root / f"overlap_{freq*2}day"):
                                if d.exists():
                                    out_paths.extend([str(p) for p in sorted(d.glob("*.tif"))])
                            self._record_artifacts(
                                pipeline_id=int(pipeline.id),
                                job_id=int(job.id),
                                step_type="rs_preprocessing",
                                paths=out_paths,
                                artifact_type="file",
                                extra={"workdir": w, "frequency": freq},
                            )
                        elif step_type == "rice_inference":
                            out = (md.get("outputs") or {}) if isinstance(md, dict) else {}
                            out_paths = list((out.get("outputs") or [])) if isinstance(out, dict) else []
                            self._record_artifacts(
                                pipeline_id=int(pipeline.id),
                                job_id=int(job.id),
                                step_type="rice_inference",
                                paths=[str(p) for p in out_paths],
                                artifact_type="file",
                            )
                    except Exception:
                        pass

                if results[step_name].get("status") == JobStatus.FAILED.value or results[step_name].get("status") == "failed":
                    raise Exception(f"Step {step_name} failed: {results[step_name].get('error')}")

            pipeline.status = JobStatus.COMPLETED
            pipeline.completed_at = datetime.utcnow()
            pipeline.results = results

            # Sanity cleanup after successful pipeline (default OFF).
            # Cleanup only runs when user/operator explicitly enabled it.
            cleanup_raw = bool(pipeline_config.get("cleanup_raw", False))
            cleanup_after_publish = bool(pipeline_config.get("cleanup_after_publish", False))
            if cleanup_raw:
                has_publish = any((s.get("type") == "geoserver_publish") for s in (pipeline_config.get("steps") or []))
                if (cleanup_after_publish and has_publish) or (not cleanup_after_publish):
                    try:
                        ctx = dict(pipeline_config.get("cleanup_context") or {})
                        ctx["delete_downloads"] = True
                        ctx["full_intermediate_cleanup"] = True
                        # infer best step job ids from results
                        for k in ("sentinel_download", "rs_preprocessing", "rice_inference"):
                            if k in results and isinstance(results[k], dict) and results[k].get("job_id"):
                                ctx = {**ctx, f"{k}_job_id": results[k]["job_id"]}
                        # Also include legacy names for convenience
                        if "sentinel_download_job_id" in ctx:
                            ctx["step1_job_id"] = ctx["sentinel_download_job_id"]
                        if "rs_preprocessing_job_id" in ctx:
                            ctx["step2_job_id"] = ctx["rs_preprocessing_job_id"]
                        if "rice_inference_job_id" in ctx:
                            ctx["step3_job_id"] = ctx["rice_inference_job_id"]
                        self._sanity_cleanup_after_success(context=ctx, logger=None)
                    except Exception:
                        pass

            # Sync checkpoint + reschedule next cron (manual opt-in or cron-armed).
            try:
                pname = str(pipeline.pipeline_name or pipeline_config.get("name") or "")
                if pname in ("master_pipeline", "master_pipeline_cron") or bool(
                    pipeline_config.get("schedule_from_this_run") or pipeline_config.get("sync_scope")
                ):
                    from app.main import on_master_pipeline_completed

                    on_master_pipeline_completed(
                        pipeline_id=int(pipeline.id),
                        pipeline_name=pname,
                        pipeline_config=dict(pipeline_config or {}),
                        completed_at=pipeline.completed_at,
                    )
            except Exception:
                pass

        except Exception as e:
            pipeline.status = JobStatus.FAILED
            pipeline.error_message = str(e)
            pipeline.completed_at = datetime.utcnow()
        finally:
            self.db_session.commit()

        return pipeline
