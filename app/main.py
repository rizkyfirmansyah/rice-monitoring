"""FastAPI application main entry point"""
from fastapi import FastAPI, Depends, HTTPException, BackgroundTasks, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, FileResponse
from sqlalchemy.orm import Session
from sqlalchemy import text
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field
from datetime import date, datetime
from pathlib import Path
from datetime import timedelta
import logging
import json
import os
import re
import shutil
import tempfile
import zipfile

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.database import Base, engine, get_db, SessionLocal, Job, PipelineExecution, LogEntry, JobStatus, ConfigVar, PlatformUser
from app.orchestrator import PipelineOrchestrator
from app.config import settings
from app.services import config_store
from app.services import auth_users as auth_users_svc
from app.services import master_schedule as master_schedule_svc
from app.services.rice_mapper_lib.models.paths import RiceMapperPaths, slugify_aoi
from app.services.rice_mapper_lib.models.optical_source import infer_optical_source_from_flags

# Create tables on startup
Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="Rice Monitoring Microservice",
    description="A microservice to orchestrate Sentinel & Landsat data processing for rice paddy monitoring",
    version="2.0.0"
)

logger = logging.getLogger(__name__)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def _project_root_dir() -> Path:
    """
    Best-effort resolve of the project root directory.

    In Docker, `app/main.py` is typically `/app/app/main.py` → project root `/app`.
    In local dev, it is `<repo>/app/main.py` → project root `<repo>`.
    """
    return Path(__file__).resolve().parent.parent


def _env_file_path() -> Path:
    """Absolute `.env` path (avoid cwd-dependent Path('.env'))."""
    return _project_root_dir() / ".env"


def _format_env_value(value: str) -> str:
    """Quote .env values when needed so spaces/special chars round-trip safely."""
    s = "" if value is None else str(value)
    if s == "":
        return '""'
    needs_quotes = any(ch in s for ch in (' ', '#', '"', "'", '\n', '\r', '\t', '=', '$'))
    if not needs_quotes and s.strip() == s:
        return s
    escaped = s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
    return f'"{escaped}"'


def _upsert_env_file(updates: Dict[str, Any]) -> Path:
    """
    Merge key/value updates into the project `.env` file.

    - Preserves comments and blank lines
    - Updates existing keys in place
    - Appends new keys at the end
    - Removes keys when value is None
    """
    env_path = _env_file_path()
    env_path.parent.mkdir(parents=True, exist_ok=True)

    upserts: Dict[str, Optional[str]] = {}
    for raw_key, raw_val in (updates or {}).items():
        key = str(raw_key or "").strip()
        if not key or key.startswith("__"):
            continue
        upserts[key] = None if raw_val is None else str(raw_val)

    existing_lines: List[str] = []
    if env_path.exists():
        existing_lines = env_path.read_text(encoding="utf-8").splitlines()

    seen: set[str] = set()
    out_lines: List[str] = []
    for line in existing_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            out_lines.append(line)
            continue
        key, _sep, _rest = line.partition("=")
        key = key.strip()
        if key not in upserts:
            out_lines.append(line)
            continue
        seen.add(key)
        new_val = upserts[key]
        if new_val is None:
            continue
        out_lines.append(f"{key}={_format_env_value(new_val)}")

    for key, new_val in upserts.items():
        if key in seen or new_val is None:
            continue
        out_lines.append(f"{key}={_format_env_value(new_val)}")

    content = "\n".join(out_lines)
    if content and not content.endswith("\n"):
        content += "\n"
    env_path.write_text(content, encoding="utf-8")
    return env_path


def _frontend_build_dir() -> Path:
    """
    Resolve the React build directory robustly.

    Background jobs may call os.chdir(...), so using relative paths (like "web/dist")
    can intermittently fail. We anchor paths to the project root (parent of app/).
    """
    candidates = [
        _project_root_dir() / "web" / "dist",
        Path("/app/web/dist"),
        Path.cwd() / "web" / "dist",
    ]
    for c in candidates:
        if c.exists():
            return c
    return candidates[0]

frontend_build = _frontend_build_dir()
assets_dir = frontend_build / "assets"
if assets_dir.exists():
    app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")


def _districts_shp_path(shp_path: Optional[str] = None) -> Path:
    if shp_path is None or str(shp_path).strip() == "":
        return Path("/app/data") / "boundaries" / "administrative" / "district.shp"
    return Path(str(shp_path))


def _norm_name(value: Any) -> str:
    return " ".join(str(value or "").strip().lower().split())


def _parse_name_list(raw: Any) -> List[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        return [s.strip() for s in raw.split(",") if s.strip()]
    if isinstance(raw, (list, tuple, set)):
        return [str(s).strip() for s in raw if str(s).strip()]
    s = str(raw).strip()
    return [s] if s else []


def _read_districts_gdf(shp_path: Optional[str] = None):
    try:
        import geopandas as gpd
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"geopandas is required to read districts shapefile: {e}")

    shp = _districts_shp_path(shp_path)
    if not shp.exists():
        raise HTTPException(status_code=404, detail=f"Shapefile not found: {shp}")
    try:
        return gpd.read_file(shp)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error reading shapefile: {e}")


def _pick_district_field(gdf, field_name: str) -> str:
    if field_name in getattr(gdf, "columns", []):
        return field_name
    # Common variants
    for cand in ("district", "name", "NAME", "District", "DISTRICT"):
        if cand in getattr(gdf, "columns", []):
            return cand
    raise HTTPException(
        status_code=400,
        detail=f"Field '{field_name}' not found in shapefile. Available fields: {', '.join(list(getattr(gdf, 'columns', [])))}",
    )


def compute_districts_bbox(
    *,
    districts: Any,
    shp_path: Optional[str] = None,
    field_name: str = "district",
) -> Optional[List[List[float]]]:
    """
    Compute bbox for a set of district names from district.shp.
    Returns [[minx,miny],[maxx,maxy]] in EPSG:4326, or None if no match.
    """
    names = _parse_name_list(districts)
    if not names:
        return None

    gdf = _read_districts_gdf(shp_path)
    if getattr(gdf, "empty", True):
        return None

    field = _pick_district_field(gdf, field_name)
    wanted = {_norm_name(n) for n in names}
    series = gdf[field].dropna().astype(str)
    mask = series.map(lambda v: _norm_name(v) in wanted)
    sub = gdf.loc[mask]
    if getattr(sub, "empty", True):
        return None

    # Ensure WGS84 bounds
    if getattr(sub, "crs", None) is not None:
        try:
            sub = sub.to_crs(epsg=4326)
        except Exception:
            pass

    tb = [float(x) for x in sub.total_bounds.tolist()]
    if len(tb) != 4:
        return None
    minx, miny, maxx, maxy = tb
    return [[minx, miny], [maxx, maxy]]


def _load_config_vars_from_db_into_environ() -> None:
    """
    Best-effort: load config vars from Postgres into os.environ at startup.

    This makes runtime config available to code that reads os.environ (including subprocesses),
    without relying on a mutable `.env` file.
    """
    import os

    if SessionLocal is None:
        return
    db = SessionLocal()
    try:
        rows = db.query(ConfigVar).all()
        for r in rows:
            if not r.key:
                continue
            # Keep empty string if user explicitly set it; allow None to unset.
            if r.value is None:
                os.environ.pop(r.key, None)
            else:
                os.environ[r.key] = str(r.value)
    finally:
        db.close()


def _seed_config_vars_from_env_if_empty() -> None:
    """
    One-time bootstrap: if config_vars is empty, seed it from `.env`.

    This allows migrating from a legacy `.env`-backed config to DB-backed config without
    manually re-entering everything. We only seed keys that are meant to be runtime-editable
    (AOI_SLUG and BALI_*).
    """
    if SessionLocal is None:
        return

    env_file = _env_file_path()
    if not env_file.exists():
        return

    db = SessionLocal()
    try:
        exists_any = db.query(ConfigVar).limit(1).first() is not None
        if exists_any:
            return

        seeded: Dict[str, str] = {}
        with open(env_file, "r") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip()
                if not (key == "AOI_SLUG" or key.startswith("BALI_")):
                    continue
                if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
                    value = value[1:-1]
                seeded[key] = value

        if not seeded:
            return

        for k, v in seeded.items():
            db.add(ConfigVar(key=k, value=v))
        db.commit()
    except Exception:
        db.rollback()
    finally:
        db.close()


@app.on_event("startup")
def _startup_load_config_vars():
    _seed_config_vars_from_env_if_empty()
    _load_config_vars_from_db_into_environ()
    _initialize_geoserver_instance()


def _initialize_geoserver_instance() -> None:
    """
    Best-effort GeoServer bootstrap from runtime configuration.

    Only these runtime keys are used for instance initialization:
    - GEOSERVER_WORKSPACE
    - GEOSERVER_STORE_NAME
    """
    import os

    try:
        from app.services.geoserver import GeoServerClient

        workspace = (
            os.environ.get("GEOSERVER_WORKSPACE")
            or getattr(settings, "GEOSERVER_WORKSPACE", None)
            or "rice_monitoring"
        )
        store_name = (
            os.environ.get("GEOSERVER_STORE_NAME")
            or getattr(settings, "GEOSERVER_STORE_NAME", None)
            or "inference_store"
        )

        client = GeoServerClient(workspace=str(workspace))
        client.create_workspace(str(workspace))

        # Optional datastore bootstrap when DB URL is available.
        db_url = os.environ.get("DATABASE_URL") or getattr(settings, "DATABASE_URL", None)
        if db_url and store_name:
            client.create_postgis_datastore(str(store_name), str(db_url), schema="public")
    except Exception as e:
        logger.warning(f"GeoServer initialization skipped: {e}")


# Pydantic models for request/response
class JobCreate(BaseModel):
    job_type: str
    config: dict = Field(default_factory=dict)
    pipeline_id: Optional[int] = None
    resume_from_job_id: Optional[int] = None
    resume_from_pipeline_id: Optional[int] = None
    reuse_previous: Optional[bool] = True


class PipelineCreate(BaseModel):
    name: str
    steps: List[dict]


class MasterPipelineRequest(BaseModel):
    """Optional overrides for the master pipeline run."""
    # Sentinel download
    bounds: Optional[List[List[float]]] = None
    years: Optional[List[int]] = None
    months: Optional[List[int]] = None
    # Default downloads: S1 + HLS optical; Sentinel-2 L2A (s2) and ECOSTRESS are opt-in via UI.
    collection: Any = Field(default_factory=lambda: ["s1", "HLSS30", "HLSL30"])
    search_method: str = "intersect"
    overlap: float = 25.0
    sentinel_option: str = "fetch"  # fetch | metadata
    sentinel_workdir: Optional[str] = None

    # RS preprocessing
    rs_year: Optional[int] = None
    sensor: str = "sentinel30"
    frequency: int = 30
    rs_overlap: bool = False
    index: str = "NDVI"
    rs_steps: Optional[List[str]] = None
    # Step 2: HLS S30/L30 mosaic→merge path vs Sentinel-2 L2A BOA NDVI temporal stacks (explicit toggles).
    hls_preprocessing_enabled: bool = True
    s2_l2a_ndvi_enabled: bool = False

    # Rice ML
    include_training: bool = False
    aoi: Optional[List[str]] = None  # e.g. ["Tabanan", "Gianyar"] - list of district names
    inference_steps: Optional[List[dict]] = None
    ts_max_workers: Optional[int] = None
    infer_max_workers: Optional[int] = None
    infer_slice_cpu_threads: Optional[int] = None
    infer_model_n_jobs: Optional[int] = None
    # Step 4 (optional): rice phenology classification from Step-3 outputs
    phenology_processing_enabled: bool = False
    phenology_step3_rice_extent_tif: Optional[str] = None
    phenology_composite_days: int = 30
    phenology_composite_agg: str = "median"
    phenology_thresholds: Dict[str, float] = Field(default_factory=dict)
    # When true, a successful run writes the sync checkpoint and reschedules
    # next cron to last_success + Sync Cadence. When false, one-shot only.
    schedule_from_this_run: bool = True
    # Safety default: never delete raw/intermediate/downloaded artifacts
    # unless operator explicitly opts in.
    cleanup_raw: bool = False
    cleanup_after_publish: bool = False


PHENOLOGY_THRESHOLD_DEFAULTS: Dict[str, float] = {
    "flooded_ndvi_last_max": 0.40,
    "flooded_lswi_last_min": 0.10,
    "flooded_vh_last_max": -15.0,
    "vegetative_ndvi_last_min": 0.40,
    "vegetative_ndvi_last_max": 0.72,
    "vegetative_ndvi_amp_min": 0.12,
    "vegetative_vh_amp_min": 0.90,
    "generative_ndvi_max_min": 0.72,
    "generative_ndvi_last_min": 0.62,
    "generative_lswi_mean_min": 0.00,
    "generative_vh_last_min": -13.5,
    "harvest_ndvi_max_min": 0.65,
    "harvest_ndvi_last_max": 0.55,
    "harvest_ndvi_amp_min": 0.18,
    "harvest_vvvh_last_min": 3.0,
    "harvest_vvvh_amp_min": 0.8,
    "harvest_vh_drop_min": 0.8,
    "fallow_ndvi_last_max": 0.35,
    "fallow_lswi_last_max": 0.05,
    "fallow_vh_last_max": -14.5,
    "fallow_vvvh_last_max": 2.2,
}

PHENOLOGY_THRESHOLDS_CONFIG_KEY = "PHENOLOGY_THRESHOLDS_APPLIED"


def _merge_phenology_thresholds(saved: Optional[Dict[str, Any]] = None) -> Dict[str, float]:
    merged = dict(PHENOLOGY_THRESHOLD_DEFAULTS)
    if not saved:
        return merged
    for key, value in saved.items():
        if key not in merged:
            continue
        try:
            merged[key] = float(value)
        except (TypeError, ValueError):
            continue
    return merged


def _load_applied_phenology_thresholds() -> tuple[Dict[str, float], Optional[str]]:
    if SessionLocal is None:
        return dict(PHENOLOGY_THRESHOLD_DEFAULTS), None
    db = SessionLocal()
    try:
        row = db.query(ConfigVar).filter(ConfigVar.key == PHENOLOGY_THRESHOLDS_CONFIG_KEY).first()
        if not row or not row.value:
            return dict(PHENOLOGY_THRESHOLD_DEFAULTS), None
        payload = json.loads(row.value)
        if not isinstance(payload, dict):
            return dict(PHENOLOGY_THRESHOLD_DEFAULTS), None
        saved = payload.get("thresholds") if isinstance(payload.get("thresholds"), dict) else payload
        applied_at = payload.get("applied_at") if isinstance(payload.get("applied_at"), str) else None
        return _merge_phenology_thresholds(saved), applied_at
    except Exception:
        return dict(PHENOLOGY_THRESHOLD_DEFAULTS), None
    finally:
        db.close()


class PhenologyThresholdsPayload(BaseModel):
    thresholds: Dict[str, float] = Field(default_factory=dict)


# -----------------------------------------------------------------------------
# Master pipeline scheduler + shared step builder
# -----------------------------------------------------------------------------

_scheduler: Optional[BackgroundScheduler] = None
# In-memory mirror of MASTER_PIPELINE_CRON_ARMED (persisted in ConfigVar).
_master_cron_armed: bool = False


def _ensure_background_scheduler() -> Optional[BackgroundScheduler]:
    """Create and start the shared APScheduler instance when needed."""
    global _scheduler
    if SessionLocal is None:
        return None
    if _scheduler is None:
        _scheduler = BackgroundScheduler(timezone=settings.MASTER_PIPELINE_CRON_TIMEZONE)
        _scheduler.start()
    return _scheduler


def _run_stale_job_detector():
    """Periodic scan for hung RUNNING jobs (no recent log activity)."""
    if SessionLocal is None:
        return
    db = SessionLocal()
    try:
        from app.stale_job_detector import scan_and_fail_stale_jobs

        result = scan_and_fail_stale_jobs(db, dry_run=False)
        if result.failed:
            ids = [a.job_id for a in result.failed]
            logger.warning(
                "Stale job detector auto-failed %s job(s): %s",
                len(result.failed),
                ids,
            )
    except Exception as e:
        logger.warning("Stale job detector scan failed: %s", e)
    finally:
        db.close()


def _next_run_at(hour: int, minute: int) -> datetime:
    """
    Compute the next run time at HH:MM in MASTER_PIPELINE_CRON_TIMEZONE.
    Returns a timezone-aware datetime so APScheduler interprets it correctly.
    """
    try:
        from zoneinfo import ZoneInfo

        tz = ZoneInfo(settings.MASTER_PIPELINE_CRON_TIMEZONE or "UTC")
    except Exception:
        tz = None

    now = datetime.now(tz) if tz is not None else datetime.now()
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= now:
        candidate = candidate + timedelta(days=1)
    return candidate


def _schedule_payload(*, next_run_time: Optional[str] = None, message: Optional[str] = None) -> Dict[str, Any]:
    """Shared response shape for schedule GET/POST/disable."""
    global _scheduler, _master_cron_armed
    scheduled_time = f"{int(settings.MASTER_PIPELINE_CRON_HOUR):02d}:{int(settings.MASTER_PIPELINE_CRON_MINUTE):02d}"
    interval_days = int(settings.MASTER_PIPELINE_CRON_INTERVAL_DAYS)
    tz = settings.MASTER_PIPELINE_CRON_TIMEZONE

    checkpoint = None
    next_window = None
    db = None
    try:
        if SessionLocal is not None:
            db = SessionLocal()
            checkpoint = master_schedule_svc.load_sync_checkpoint(db)
            _master_cron_armed = master_schedule_svc.is_cron_armed(db)
    except Exception:
        checkpoint = master_schedule_svc.load_sync_checkpoint(None)
        try:
            _master_cron_armed = master_schedule_svc.is_cron_armed(None)
        except Exception:
            pass
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:
                pass

    if next_run_time is None and _scheduler is not None and _master_cron_armed:
        job = _scheduler.get_job("master_pipeline_cron")
        if job is not None and getattr(job, "next_run_time", None) is not None:
            next_run_time = job.next_run_time.isoformat()
    if not _master_cron_armed:
        next_run_time = None

    if isinstance(checkpoint, dict):
        try:
            ny, nm = master_schedule_svc.advance_year_month_window(
                checkpoint.get("years"),
                checkpoint.get("months"),
            )
            next_window = {"years": ny, "months": nm}
        except Exception:
            next_window = None

    out: Dict[str, Any] = {
        "enabled": bool(settings.MASTER_PIPELINE_CRON_ENABLED) and bool(_master_cron_armed),
        "cron_enabled": bool(settings.MASTER_PIPELINE_CRON_ENABLED),
        "armed": bool(_master_cron_armed),
        "scheduled_time": scheduled_time,
        "interval_days": interval_days,
        "timezone": tz,
        "next_run_time": next_run_time,
        "checkpoint": checkpoint,
        "next_window": next_window,
    }
    if message:
        out["message"] = message
    return out


def _register_master_cron_job(*, start_date: datetime, interval_days: int) -> Optional[str]:
    """Replace the master cron IntervalTrigger job. Returns next_run_time ISO or None."""
    global _scheduler
    scheduler = _ensure_background_scheduler()
    if scheduler is None:
        return None
    scheduler.add_job(
        _cron_run_master_pipeline,
        trigger=IntervalTrigger(days=max(1, int(interval_days)), start_date=start_date),
        id="master_pipeline_cron",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=3600,
    )
    job = scheduler.get_job("master_pipeline_cron")
    if job is not None and getattr(job, "next_run_time", None) is not None:
        return job.next_run_time.isoformat()
    return None


def _remove_master_cron_job() -> None:
    global _scheduler
    if _scheduler is None:
        return
    try:
        _scheduler.remove_job("master_pipeline_cron")
    except Exception:
        pass


def on_master_pipeline_completed(
    *,
    pipeline_id: int,
    pipeline_name: str,
    pipeline_config: Dict[str, Any],
    completed_at: Optional[datetime] = None,
) -> None:
    """
    Persist sync checkpoint and reschedule next cron after a successful master run.
    Called from the orchestrator (lazy import) on COMPLETED.
    """
    global _master_cron_armed
    if SessionLocal is None:
        return

    schedule_from_this_run = bool(pipeline_config.get("schedule_from_this_run", False))
    source = "cron" if str(pipeline_name or "").endswith("_cron") or str(pipeline_name) == "master_pipeline_cron" else "manual"

    # Cron completions always checkpoint+reschedule when armed.
    # Manual completions only when the per-run opt-in was set.
    if source == "manual" and not schedule_from_this_run:
        return

    db = SessionLocal()
    try:
        if source == "cron" and not master_schedule_svc.is_cron_armed(db):
            return

        sync_scope = pipeline_config.get("sync_scope")
        if not isinstance(sync_scope, dict) or not sync_scope:
            logger.warning(
                "Master pipeline %s completed without sync_scope; skipping checkpoint",
                pipeline_id,
            )
            return

        # Prefer years/months actually used in Step 1 when present in steps.
        steps = pipeline_config.get("steps") or []
        for st in steps:
            if not isinstance(st, dict):
                continue
            if str(st.get("type") or st.get("name") or "") != "sentinel_download":
                continue
            cfg = st.get("config") or {}
            ys = cfg.get("years") or cfg.get("YEARS")
            ms = cfg.get("months") or cfg.get("MONTHS")
            if ys:
                try:
                    sync_scope = {
                        **sync_scope,
                        "years": [int(x) for x in (ys if isinstance(ys, list) else [ys])],
                    }
                except Exception:
                    pass
            if ms:
                try:
                    sync_scope = {
                        **sync_scope,
                        "months": [int(x) for x in (ms if isinstance(ms, list) else [ms])],
                    }
                except Exception:
                    pass
            break

        ts = completed_at or datetime.utcnow()
        checkpoint = master_schedule_svc.build_checkpoint(
            sync_scope=sync_scope,
            pipeline_id=pipeline_id,
            source=source,
            last_successful_sync_at=ts,
        )
        master_schedule_svc.save_sync_checkpoint(db, checkpoint)

        if source == "manual" and schedule_from_this_run:
            master_schedule_svc.set_cron_armed(db, True)
            _master_cron_armed = True

        if not master_schedule_svc.is_cron_armed(db):
            return

        if not settings.MASTER_PIPELINE_CRON_ENABLED:
            return

        interval_days = int(settings.MASTER_PIPELINE_CRON_INTERVAL_DAYS)
        # Prefer cadence stored on the successful run scope when present.
        try:
            freq = int(sync_scope.get("frequency") or interval_days)
            if freq >= 1:
                interval_days = freq
                settings.MASTER_PIPELINE_CRON_INTERVAL_DAYS = freq
        except Exception:
            pass

        next_dt = master_schedule_svc.compute_next_run_after_success(
            last_successful_sync_at=ts,
            interval_days=interval_days,
            hour=int(settings.MASTER_PIPELINE_CRON_HOUR),
            minute=int(settings.MASTER_PIPELINE_CRON_MINUTE),
            tz_name=str(settings.MASTER_PIPELINE_CRON_TIMEZONE or "UTC"),
        )
        next_iso = _register_master_cron_job(start_date=next_dt, interval_days=interval_days)
        logger.info(
            "Master pipeline %s checkpoint saved; next cron at %s (interval=%sd)",
            pipeline_id,
            next_iso or next_dt.isoformat(),
            interval_days,
        )
    except Exception as e:
        logger.warning("Failed to persist sync checkpoint / reschedule: %s", e)
    finally:
        db.close()


def _build_master_steps(req: MasterPipelineRequest) -> List[dict]:
    """
    Build the full master pipeline steps list (1→4).
    Shared by HTTP endpoint and the cron scheduler so behavior is consistent.
    """
    import os

    # Refresh runtime config from Postgres (so UI changes apply immediately).
    # The UI also syncs values into `.env`; DB remains the runtime source of truth.
    _load_config_vars_from_db_into_environ()
    
    default_bounds = [[114.431628, -8.061622], [115.712436, -8.849259]]
    # Bounds selection priority:
    # 1) explicit req.bounds
    # 2) bbox derived from selected AOI districts
    # 3) Bali-wide default
    bounds = req.bounds or compute_districts_bbox(districts=req.aoi) or default_bounds

    fields_set = getattr(req, "model_fields_set", getattr(req, "__fields_set__", set()))

    def _int_list_from_env(raw: Any) -> List[int]:
        if raw is None:
            return []
        txt = str(raw).strip()
        if not txt:
            return []
        if txt.startswith("[") and txt.endswith("]"):
            txt = txt[1:-1]
        out: List[int] = []
        for tok in txt.split(","):
            tok = tok.strip().strip("'").strip('"')
            if not tok:
                continue
            try:
                out.append(int(tok))
            except Exception:
                continue
        return out

    def _pick_req_or_env(field_name: str, env_key: str, default: Any) -> Any:
        if field_name in fields_set:
            return getattr(req, field_name)
        v = os.environ.get(env_key)
        if v is None or str(v).strip() == "":
            return default
        return v

    env_years = _int_list_from_env(os.environ.get("YEARS"))
    env_months = _int_list_from_env(os.environ.get("MONTHS"))

    def _norm_master_years(raw: Any) -> Optional[List[int]]:
        if raw is None:
            return None
        if isinstance(raw, (list, tuple)):
            out: List[int] = []
            for x in raw:
                try:
                    out.append(int(x))
                except Exception:
                    continue
            return out if out else None
        try:
            return [int(raw)]
        except Exception:
            return None

    explicit_req_years = _norm_master_years(req.years)

    # Calculate month/year window:
    # priority: explicit request > env/config vars > rolling last 6 months.
    if req.months is None and not env_months:
        now = datetime.now()
        current_year = now.year
        current_month = now.month

        months_list: List[int] = []
        years_set = set()
        for i in range(6):
            month_offset = current_month - i
            year = current_year
            while month_offset <= 0:
                month_offset += 12
                year -= 1
            months_list.append(month_offset)
            years_set.add(year)
        months_list.reverse()
        months = months_list
        years = sorted(list(years_set)) if explicit_req_years is None else explicit_req_years
    elif req.months is None and env_months:
        months = env_months
        years = explicit_req_years or env_years or [int(os.environ.get("DATA_YEAR", os.environ.get("HLS_YEAR", "2024")))]
    else:
        months = req.months
        years = explicit_req_years or env_years or [int(os.environ.get("DATA_YEAR", os.environ.get("HLS_YEAR", "2024")))]

    raw_collection = _pick_req_or_env("collection", "COLLECTION", req.collection)
    if isinstance(raw_collection, str) and "," in raw_collection:
        collection_val: Any = [s.strip() for s in raw_collection.split(",") if s.strip()]
    else:
        collection_val = raw_collection
    search_method_val = _pick_req_or_env("search_method", "SEARCH_METHOD", req.search_method)
    sentinel_option_val = (
        _pick_req_or_env("sentinel_option", "SENTINEL_OPTION", req.sentinel_option)
        if os.environ.get("SENTINEL_OPTION")
        else _pick_req_or_env("sentinel_option", "OPTION", req.sentinel_option)
    )

    sentinel_workdir = req.sentinel_workdir or os.environ.get("WORKDIR_SENTINEL") or str(Path(settings.BALI_BASE_DIR) / "intermediary" / "sentinel_downloads")
    rs_year = req.rs_year or years[0]
    rs_steps = req.rs_steps or ["mosaic", "indices", "merge", "count_valid"]

    # ML defaults
    aoi = req.aoi or os.environ.get("BALI_AOI_NAMES", "Tabanan").split(",")[0].strip() or "Tabanan"
    ts_default_workers = max(1, int(config_store.get_int("BALI_TS_MAX_WORKERS", 1)))
    infer_default_workers = max(1, int(config_store.get_int("BALI_INFER_MAX_WORKERS", 1)))
    ts_workers = int(req.ts_max_workers) if req.ts_max_workers is not None else ts_default_workers
    infer_workers = int(req.infer_max_workers) if req.infer_max_workers is not None else infer_default_workers
    infer_slice_threads = (
        int(req.infer_slice_cpu_threads)
        if req.infer_slice_cpu_threads is not None
        else (1 if infer_workers > 1 else 0)
    )
    infer_model_jobs = (
        int(req.infer_model_n_jobs)
        if req.infer_model_n_jobs is not None
        else (1 if infer_workers > 1 else 0)
    )
    xgb_model_path_cfg = str(
        os.environ.get("XGB_MODEL_PATH")
        or config_store.get_str("XGB_MODEL_PATH", "")
        or getattr(settings, "XGB_MODEL_PATH", "")
        or (getattr(settings, "model_extra", {}) or {}).get("XGB_MODEL_PATH", "")
        or ""
    ).strip()

    include_lswi_cog_default = config_store.get_bool("INCLUDE_VALID_VALUES_LSWI_COG", True)
    inference_steps = req.inference_steps or [
        # Automatically keep Step-3 optical stack preparation in sync with reference flow.
        {"name": "merge_year_ndvi", "type": "merge_year", "config": {"aoi": aoi, "index": "NDVI"}},
        {"name": "count_valid_ndvi", "type": "count_valid", "config": {"aoi": aoi, "index": "NDVI"}},
        {"name": "create_valid_values_cog_ndvi", "type": "create_valid_values_cog", "config": {"aoi": aoi, "index": "NDVI"}},
        {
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
        },
        {"name": "reproject_s1", "type": "reproject_s1", "config": {"aoi": aoi}},
        {"name": "extract_vv_vh", "type": "extract_vv_vh", "config": {"aoi": aoi}},
        {"name": "prepare_pairs", "type": "prepare_pairs", "config": {"aoi": aoi, "skip_if_exists": True}},
        {"name": "run_pairs", "type": "run_pairs", "config": {"aoi": aoi, "skip_if_exists": True}},
        {"name": "build_id_slices", "type": "build_id_slices", "config": {"aoi": aoi, "num_slices": 90, "skip_if_exists": True}},
        {
            "name": "run_timeseries_array",
            "type": "run_timeseries_array",
            "config": {"aoi": aoi, "num_slices": 90, "max_workers": int(ts_workers)},
        },
        {
            "name": "run_inference_array",
            "type": "run_inference_array",
            "config": {
                "aoi": aoi,
                "num_slices": 90,
                "auto_train_if_missing": True,
                **({"xgb_model_path": xgb_model_path_cfg} if xgb_model_path_cfg else {}),
                "max_workers": int(infer_workers),
                **({"slice_cpu_threads": int(infer_slice_threads)} if int(infer_slice_threads) > 0 else {}),
                **({"model_n_jobs": int(infer_model_jobs)} if int(infer_model_jobs) > 0 else {}),
            },
        },
        {"name": "merge_inference_to_tif", "type": "merge_inference_to_tif", "config": {"aoi": aoi, "variant_tag": "xgb"}},
    ]
    if (not req.inference_steps) and include_lswi_cog_default:
        inference_steps[3:3] = [
            {"name": "merge_year_lswi", "type": "merge_year", "config": {"aoi": aoi, "index": "LSWI"}},
            {"name": "count_valid_lswi", "type": "count_valid", "config": {"aoi": aoi, "index": "LSWI"}},
            {"name": "create_valid_values_cog_lswi", "type": "create_valid_values_cog", "config": {"aoi": aoi, "index": "LSWI"}},
        ]

    # If caller supplies custom inference_steps, inject default worker knobs when missing
    # so cron/master metadata remains explicit and reproducible.
    if req.inference_steps:
        patched_steps: List[dict] = []
        for st in inference_steps:
            st_copy = dict(st or {})
            st_type = str(st_copy.get("type") or st_copy.get("name") or "").strip()
            st_cfg = dict(st_copy.get("config") or {})
            if st_type == "run_timeseries_array" and "max_workers" not in st_cfg:
                st_cfg["max_workers"] = int(ts_workers)
            if st_type == "run_inference_array":
                if "max_workers" not in st_cfg:
                    st_cfg["max_workers"] = int(infer_workers)
                if "slice_cpu_threads" not in st_cfg and int(infer_slice_threads) > 0:
                    st_cfg["slice_cpu_threads"] = int(infer_slice_threads)
                if "model_n_jobs" not in st_cfg and int(infer_model_jobs) > 0:
                    st_cfg["model_n_jobs"] = int(infer_model_jobs)
                if "xgb_model_path" not in st_cfg and xgb_model_path_cfg:
                    st_cfg["xgb_model_path"] = xgb_model_path_cfg
            st_copy["config"] = st_cfg
            patched_steps.append(st_copy)
        inference_steps = patched_steps

    optical_source = infer_optical_source_from_flags(
        s2_l2a_enabled=bool(req.s2_l2a_ndvi_enabled),
        hls_enabled=bool(req.hls_preprocessing_enabled),
    )
    for st in inference_steps:
        st_type = str(st.get("type") or st.get("name") or "").strip()
        if st_type == "prep_inference":
            st_cfg = dict(st.get("config") or {})
            st_cfg["optical_source"] = optical_source
            st["config"] = st_cfg

    steps: List[dict] = [
        {
            "name": "sentinel_download",
            "type": "sentinel_download",
            "config": {
                "WORKDIR": sentinel_workdir,
                "BOUNDS": bounds,
                "YEARS": years,
                "MONTHS": months,
                "COLLECTION": collection_val,
                "SEARCH_METHOD": search_method_val,
                "OVERLAP": req.overlap,
                "workdir": sentinel_workdir,
                "bounds": bounds,
                "years": years,
                "months": months,
                "collection": collection_val,
                "search_method": search_method_val,
                "overlap": req.overlap,
                "option": sentinel_option_val,
            },
        },
        {
            "name": "rs_preprocessing",
            "type": "rs_preprocessing",
            "config": {
                "workdir": str(Path(settings.BALI_BASE_DIR) / "intermediary"),
                "year": rs_year,
                "sensor": req.sensor,
                "frequency": req.frequency,
                "overlap": req.rs_overlap,
                "index": req.index,
                "steps": rs_steps,
                "skip_if_exists": True,
                "outdir": "mosaic_imageries",
                "hls_preprocessing_enabled": bool(req.hls_preprocessing_enabled),
                "s2_l2a_ndvi_enabled": bool(req.s2_l2a_ndvi_enabled),
                "env": {"workdir": str(Path(settings.BALI_BASE_DIR) / "intermediary")},
            },
        },
    ]

    if req.include_training:
        steps.append(
            {
                "name": "rice_training",
                "type": "rice_training",
                "config": {
                    "aoi": aoi,
                    "env": {},
                    "data_year": int(rs_year),
                    "rs_year": int(rs_year),
                    "year": int(rs_year),
                },
            }
        )

    rice_inference_cfg: Dict[str, Any] = {
        "steps": inference_steps,
        "env": {},
        "use_keyed_model": False,
        # Optical merge / COG / feature year must match Step 1–2 calendar year.
        # Without this, rice_inference falls back to global DATA_YEAR (often stale).
        "data_year": int(rs_year),
        "rs_year": int(rs_year),
        "year": int(rs_year),
        "aoi": aoi,
    }
    if xgb_model_path_cfg:
        rice_inference_cfg["xgb_model_path"] = xgb_model_path_cfg
        rice_inference_cfg["pinned_xgb_model_path"] = xgb_model_path_cfg
    steps.append({"name": "rice_inference", "type": "rice_inference", "config": rice_inference_cfg})

    # Optional Step 4: rice phenology from Step-3 inference outputs.
    if bool(req.phenology_processing_enabled):
        allowed_aggs = {"median", "mean", "min", "max"}
        agg = str(req.phenology_composite_agg or "median").strip().lower() or "median"
        if agg not in allowed_aggs:
            agg = "median"

        composite_days = int(req.phenology_composite_days or 30)
        if composite_days < 1:
            composite_days = 30

        merged_thresholds: Dict[str, float] = dict(PHENOLOGY_THRESHOLD_DEFAULTS)
        for k, v in (req.phenology_thresholds or {}).items():
            if k in merged_thresholds:
                try:
                    merged_thresholds[k] = float(v)
                except Exception:
                    continue

        base_dir = str(
            os.environ.get("BALI_BASE_DIR")
            or config_store.get_str("BALI_BASE_DIR", "")
            or str(Path(settings.BALI_BASE_DIR))
        ).strip() or str(Path(settings.BALI_BASE_DIR))
        aoi_slug = slugify_aoi([aoi])
        default_step3_rice_extent = str(Path(base_dir) / "results" / "inference" / f"{aoi_slug}_class_xgb.tif")
        step3_rice_extent_tif = str(req.phenology_step3_rice_extent_tif or default_step3_rice_extent).strip()
        phenology_paths = RiceMapperPaths(base_dir=base_dir, aoi_names=[aoi])
        phenology_data_year = int(rs_year)
        hls_merge_frequency = int(req.frequency or config_store.get_int("VALID_VALUES_FREQUENCY", 30))
        hls_merged_dir = str(
            phenology_paths.hls_merged_dir(
                year=phenology_data_year,
                frequency_days=hls_merge_frequency,
            )
        )
        ndvi_cog_path = str(phenology_paths.valid_values_ndvi_cog(year=phenology_data_year))
        s2_scenes_dir = str(phenology_paths.s2_scenes_dir(phenology_data_year))

        steps.append(
            {
                "name": "rice_phenology",
                "type": "rice_inference",
                "config": {
                    "aoi": aoi,
                    # Top-level year so execute_rice_inference pins the same calendar year as Step 1–3.
                    "data_year": phenology_data_year,
                    "rs_year": phenology_data_year,
                    "year": phenology_data_year,
                    "steps": [
                        {
                            "name": "phenology_classification",
                            "type": "phenology_classification",
                            "config": {
                                "aoi": aoi,
                                "step3_rice_extent_tif": step3_rice_extent_tif,
                                "composite_days": composite_days,
                                "composite_agg": agg,
                                "thresholds": merged_thresholds,
                                "data_year": phenology_data_year,
                                "rs_year": phenology_data_year,
                                "frequency": hls_merge_frequency,
                                "hls_merge_frequency": hls_merge_frequency,
                                "hls_merged_dir": hls_merged_dir,
                                "ndvi_cog_path": ndvi_cog_path,
                                "optical_source": optical_source,
                                "s2_scenes_dir": s2_scenes_dir,
                            },
                        }
                    ],
                },
            }
        )

    # Optional publish: inference results to GeoServer.
    # years/months/collection are also backfilled from Step 1 at runtime when missing.
    geoserver_meta = {
        "years": years,
        "months": months,
        "collection": collection_val,
        "aoi": aoi,
    }
    steps.append(
        {
            "name": "geoserver_publish",
            "type": "geoserver_publish",
            "config": {
                "input_dir": "results/inference",
                "output_format": "postgis",
                "output_dir": "results/inference/vectors",
                "class_value": 1,
                "pattern": "*_class_xgb.tif",
                "postgis_upsert": True,
                "geoserver_postgis_publish": True,
                "geoserver_store_name": "inference_store",
                **geoserver_meta,
            },
        }
    )

    # If Step 4 phenology is enabled, also publish phenology outputs to GeoServer.
    if bool(req.phenology_processing_enabled):
        steps.append(
            {
                "name": "geoserver_publish_phenology",
                "type": "geoserver_publish",
                "config": {
                    "input_dir": "results/phenology",
                    "output_format": "vector",
                    "output_dir": "results/phenology/vectors",
                    "class_value": 1,
                    "pattern": "*_phenology_*.tif",
                    "postgis_upsert": True,
                    "geoserver_postgis_publish": True,
                    "geoserver_store_name": "rice_phenology",
                    "geoserver_schema": "public",
                    "geoserver_style_profile": "phenology_stages",
                    **geoserver_meta,
                },
            }
        )

    return steps


def _cron_run_master_pipeline():
    """Cron-triggered master pipeline run (creates DB row + runs full pipeline)."""
    global _master_cron_armed
    if SessionLocal is None:
        return
    db = SessionLocal()
    try:
        _master_cron_armed = master_schedule_svc.is_cron_armed(db)
        if not _master_cron_armed:
            logger.info("Master cron fired but not armed; skipping")
            return

        checkpoint = master_schedule_svc.load_sync_checkpoint(db)
        if not checkpoint:
            logger.warning("Master cron armed but no sync checkpoint; skipping")
            return

        kwargs = master_schedule_svc.request_kwargs_from_checkpoint(checkpoint, advance_window=True)
        # Cadence for RS frequency stays on checkpoint; interval days come from settings.
        req = MasterPipelineRequest(**kwargs)
        steps = _build_master_steps(req)
        sync_scope = master_schedule_svc.build_sync_scope_from_request(req)
        # Prefer resolved years/months from Step 1 config in built steps
        for st in steps:
            if isinstance(st, dict) and str(st.get("type") or "") == "sentinel_download":
                cfg = st.get("config") or {}
                ys = cfg.get("years") or cfg.get("YEARS")
                ms = cfg.get("months") or cfg.get("MONTHS")
                if ys:
                    sync_scope["years"] = [int(x) for x in (ys if isinstance(ys, list) else [ys])]
                if ms:
                    sync_scope["months"] = [int(x) for x in (ms if isinstance(ms, list) else [ms])]
                break

        pipeline_obj = PipelineExecution(
            pipeline_name="master_pipeline_cron",
            status=JobStatus.PENDING,
            steps=steps,
            current_step=0,
        )
        db.add(pipeline_obj)
        db.commit()
        db.refresh(pipeline_obj)

        orch = PipelineOrchestrator(db)
        orch.execute_full_pipeline_existing(
            pipeline_obj.id,
            {
                "name": "master_pipeline_cron",
                "steps": steps,
                "cleanup_raw": bool(req.cleanup_raw),
                "cleanup_after_publish": bool(req.cleanup_after_publish),
                "schedule_from_this_run": True,
                "sync_scope": sync_scope,
            },
        )
    except Exception as e:
        logger.exception("Master cron run failed: %s", e)
    finally:
        db.close()


@app.on_event("startup")
def _start_master_cron():
    global _master_cron_armed
    if not settings.MASTER_PIPELINE_CRON_ENABLED:
        return
    scheduler = _ensure_background_scheduler()
    if scheduler is None:
        return

    # Restore armed flag from ConfigVar / env
    db = None
    try:
        if SessionLocal is not None:
            db = SessionLocal()
            _master_cron_armed = master_schedule_svc.is_cron_armed(db)
            checkpoint = master_schedule_svc.load_sync_checkpoint(db)
        else:
            checkpoint = None
            _master_cron_armed = master_schedule_svc.is_cron_armed(None)
    except Exception:
        checkpoint = None
        _master_cron_armed = False
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:
                pass

    if not _master_cron_armed:
        # Keep a dormant job registration only when previously armed with a checkpoint.
        return

    interval_days = int(settings.MASTER_PIPELINE_CRON_INTERVAL_DAYS)
    hour = int(settings.MASTER_PIPELINE_CRON_HOUR)
    minute = int(settings.MASTER_PIPELINE_CRON_MINUTE)

    start_date = None
    if isinstance(checkpoint, dict) and checkpoint.get("last_successful_sync_at"):
        try:
            raw_ts = str(checkpoint["last_successful_sync_at"]).replace("Z", "+00:00")
            last_ts = datetime.fromisoformat(raw_ts)
            start_date = master_schedule_svc.compute_next_run_after_success(
                last_successful_sync_at=last_ts,
                interval_days=interval_days,
                hour=hour,
                minute=minute,
                tz_name=str(settings.MASTER_PIPELINE_CRON_TIMEZONE or "UTC"),
            )
        except Exception as e:
            logger.warning("Failed to restore next run from checkpoint: %s", e)

    if start_date is None:
        start_date = _next_run_at(hour, minute)

    _register_master_cron_job(start_date=start_date, interval_days=interval_days)


@app.on_event("startup")
def _start_stale_job_detector():
    if not settings.STALE_JOB_DETECTOR_ENABLED:
        return
    scheduler = _ensure_background_scheduler()
    if scheduler is None:
        return

    interval = max(1, int(settings.STALE_JOB_DETECTOR_INTERVAL_MINUTES))
    scheduler.add_job(
        _run_stale_job_detector,
        trigger=IntervalTrigger(minutes=interval),
        id="stale_job_detector",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=max(60, interval * 60),
    )
    logger.info("Stale job detector enabled (interval=%sm)", interval)


@app.on_event("shutdown")
def _stop_master_cron():
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None


class MasterPipelineScheduleRequest(BaseModel):
    """Update the API-side scheduler for the master pipeline."""
    scheduled_time: str  # "HH:MM" 24h
    interval_days: int = 30


class TrainingSamplesSelectRequest(BaseModel):
    path: str


def _parse_hhmm(value: str) -> tuple[int, int]:
    try:
        parts = (value or "").strip().split(":")
        if len(parts) != 2:
            raise ValueError("scheduled_time must be in HH:MM format")
        hour = int(parts[0])
        minute = int(parts[1])
        if not (0 <= hour <= 23):
            raise ValueError("hour must be between 00 and 23")
        if not (0 <= minute <= 59):
            raise ValueError("minute must be between 00 and 59")
        return hour, minute
    except ValueError:
        raise
    except Exception:
        raise ValueError("scheduled_time must be in HH:MM format")


def _ensure_master_scheduler_running():
    """Ensure the BackgroundScheduler process exists (job registration is separate)."""
    if not settings.MASTER_PIPELINE_CRON_ENABLED:
        raise HTTPException(status_code=400, detail="Master pipeline scheduler is disabled")
    scheduler = _ensure_background_scheduler()
    if scheduler is None:
        raise HTTPException(status_code=500, detail="Database is not configured")
    return scheduler


@app.get("/api/pipelines/master/schedule")
def get_master_pipeline_schedule():
    """
    Get the current master pipeline schedule (API-side APScheduler)
    plus sync checkpoint / next imagery window when available.
    """
    return _schedule_payload()


@app.post("/api/pipelines/master/schedule")
def set_master_pipeline_schedule(req: MasterPipelineScheduleRequest):
    """
    Update the master pipeline schedule at runtime.
    This does NOT require service restart and will take effect immediately.

    When a sync checkpoint exists and cron is armed, next run is computed from
    last_successful_sync_at + interval_days at the configured wall-clock time.
    Otherwise next run is the next occurrence of scheduled_time.
    """
    global _scheduler, _master_cron_armed
    if int(req.interval_days) < 1:
        raise HTTPException(status_code=400, detail="interval_days must be >= 1")
    try:
        hour, minute = _parse_hhmm(req.scheduled_time)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    _ensure_master_scheduler_running()

    # Update in-memory settings (used for display + future boot default)
    settings.MASTER_PIPELINE_CRON_HOUR = hour
    settings.MASTER_PIPELINE_CRON_MINUTE = minute
    settings.MASTER_PIPELINE_CRON_INTERVAL_DAYS = int(req.interval_days)

    start_date = _next_run_at(hour, minute)
    db = None
    try:
        if SessionLocal is not None:
            db = SessionLocal()
            _master_cron_armed = master_schedule_svc.is_cron_armed(db)
            checkpoint = master_schedule_svc.load_sync_checkpoint(db)
            if _master_cron_armed and isinstance(checkpoint, dict) and checkpoint.get("last_successful_sync_at"):
                try:
                    raw_ts = str(checkpoint["last_successful_sync_at"]).replace("Z", "+00:00")
                    last_ts = datetime.fromisoformat(raw_ts)
                    start_date = master_schedule_svc.compute_next_run_after_success(
                        last_successful_sync_at=last_ts,
                        interval_days=int(req.interval_days),
                        hour=hour,
                        minute=minute,
                        tz_name=str(settings.MASTER_PIPELINE_CRON_TIMEZONE or "UTC"),
                    )
                except Exception as e:
                    logger.warning("Schedule apply: checkpoint next-run fallback: %s", e)
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:
                pass

    next_run_time = _register_master_cron_job(
        start_date=start_date,
        interval_days=int(req.interval_days),
    ) if _master_cron_armed else None
    if not _master_cron_armed:
        _remove_master_cron_job()

    return _schedule_payload(
        next_run_time=next_run_time,
        message=f"Scheduled master pipeline at {hour:02d}:{minute:02d} every {int(req.interval_days)} days"
        + (" (armed)" if _master_cron_armed else " (saved; arm via Run Pipeline Now with schedule toggle)"),
    )


@app.post("/api/pipelines/master/schedule/disable")
def disable_master_pipeline_schedule():
    """Clear cron armed flag and remove the APScheduler job."""
    global _master_cron_armed
    db = None
    try:
        if SessionLocal is not None:
            db = SessionLocal()
            master_schedule_svc.set_cron_armed(db, False)
        _master_cron_armed = False
        _remove_master_cron_job()
        return _schedule_payload(next_run_time=None, message="Automatic runs disabled")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to disable schedule: {e}")
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:
                pass


class JobResponse(BaseModel):
    id: int
    job_type: str
    status: str
    created_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error_message: Optional[str] = None
    
    class Config:
        from_attributes = True


class PipelineResponse(BaseModel):
    id: int
    pipeline_name: str
    status: str
    current_step: int
    steps: Optional[List[dict]] = None
    created_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error_message: Optional[str] = None
    results: Optional[dict] = None
    
    class Config:
        from_attributes = True


class LogEntryResponse(BaseModel):
    id: int
    timestamp: datetime
    level: str
    module: Optional[str] = None
    logger_name: Optional[str] = None
    message: str
    exception: Optional[str] = None
    
    class Config:
        from_attributes = True


@app.get("/", response_class=HTMLResponse)
def root():
    """Root endpoint - serve frontend if available, otherwise return API info"""
    frontend_build = _frontend_build_dir()
    index_file = frontend_build / "index.html"
    if index_file.exists():
        with open(index_file, "r") as f:
            return f.read()
    # Fallback if frontend not built
    return """
    <!DOCTYPE html>
    <html>
    <head><title>Rice Pipeline Microservice API</title></head>
    <body>
        <h1>Rice Pipeline Microservice API</h1>
        <p>Version: 2.0.0</p>
        <ul>
            <li><a href="/docs">API Documentation (Swagger)</a></li>
            <li><a href="/redoc">API Documentation (ReDoc)</a></li>
            <li><a href="/api/config">Configuration API</a></li>
            <li><a href="/config">Configuration UI</a></li>
        </ul>
        <p><em>To enable the configuration UI, run 'npm run build' in the frontend directory.</em></p>
    </body>
    </html>
    """


@app.get("/config", response_class=HTMLResponse)
def config_page():
    """Serve React frontend at /config route"""
    frontend_build = _frontend_build_dir()
    index_file = frontend_build / "index.html"
    if index_file.exists():
        with open(index_file, "r") as f:
            return f.read()
    # Fallback if frontend not built
    return """
    <!DOCTYPE html>
    <html>
    <head><title>Configuration - Rice Monitoring</title></head>
    <body>
        <h1>Configuration Manager</h1>
        <p>Frontend not built. Please run 'npm run build' in the frontend directory.</p>
        <p><a href="/api/config">View Configuration API</a></p>
    </body>
    </html>
    """


@app.get("/health")
def health_check(db: Session = Depends(get_db)):
    """Health check endpoint with stale-job / worker queue summary."""
    payload: Dict[str, Any] = {
        "status": "healthy",
        "timestamp": datetime.utcnow().isoformat(),
    }
    try:
        from app.stale_job_detector import get_detector_status

        detector = get_detector_status(db)
        payload["stale_job_detector"] = detector
        if detector.get("stale_candidates", 0) > 0:
            payload["status"] = "degraded"
        workers = detector.get("workers") or {}
        if workers.get("ok") and not workers.get("workers"):
            payload["status"] = "degraded"
            payload["worker_warning"] = "No RQ workers registered in Redis"
    except Exception as e:
        payload["stale_job_detector_error"] = str(e)
    return payload


class LoginRequest(BaseModel):
    username: str
    password: str


class UserCreateRequest(BaseModel):
    username: str
    password: str
    role: str = "administrator"
    roleName: Optional[str] = None


class UserUpdateRequest(BaseModel):
    username: Optional[str] = None
    role: Optional[str] = None
    roleName: Optional[str] = None


class PasswordUpdateRequest(BaseModel):
    password: str


@app.post("/api/auth/login")
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    """Validate username/password against platform_users in Postgres."""
    auth_users_svc.ensure_default_admin(db)
    username = str(payload.username or "").strip()
    password = str(payload.password or "")
    if not username or not password:
        raise HTTPException(status_code=400, detail="Username and password are required")

    user = auth_users_svc.get_user_by_username(db, username)
    if not user or not auth_users_svc.verify_password(password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid username or password")

    return {
        "ok": True,
        "message": "Signed in successfully",
        "user": auth_users_svc.user_to_dict(user),
    }


@app.get("/api/users")
def list_platform_users(db: Session = Depends(get_db)):
    """List all platform users (passwords never included)."""
    users = auth_users_svc.list_users(db)
    return {"users": [auth_users_svc.user_to_dict(u) for u in users]}


@app.post("/api/users", status_code=201)
def create_platform_user(payload: UserCreateRequest, db: Session = Depends(get_db)):
    """Create a new platform user account."""
    auth_users_svc.ensure_default_admin(db)
    username = str(payload.username or "").strip()
    password = str(payload.password or "")
    if not username:
        raise HTTPException(status_code=400, detail="Username is required")
    if not password.strip():
        raise HTTPException(status_code=400, detail="Password is required")
    if auth_users_svc.username_taken(db, username):
        raise HTTPException(status_code=409, detail="This username is already in use")

    role = auth_users_svc.normalize_role(payload.role)
    role_name = str(payload.roleName or "").strip() or auth_users_svc.default_role_name(role)
    now = datetime.utcnow()
    user = PlatformUser(
        id=auth_users_svc.new_user_id(),
        username=username,
        password_hash=auth_users_svc.hash_password(password),
        role=role,
        role_name=role_name,
        is_system=0,
        created_at=now,
        updated_at=now,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return {
        "ok": True,
        "message": f"User '{username}' created successfully",
        "user": auth_users_svc.user_to_dict(user),
    }


@app.patch("/api/users/{user_id}")
def update_platform_user(user_id: str, payload: UserUpdateRequest, db: Session = Depends(get_db)):
    """Update username / role fields for a platform user."""
    user = auth_users_svc.get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if payload.username is not None:
        username = str(payload.username).strip()
        if not username:
            raise HTTPException(status_code=400, detail="Username is required")
        if auth_users_svc.username_taken(db, username, exclude_id=user_id):
            raise HTTPException(status_code=409, detail="This username is already in use")
        user.username = username

    if payload.role is not None:
        user.role = auth_users_svc.normalize_role(payload.role)

    if payload.roleName is not None:
        role_name = str(payload.roleName).strip()
        if not role_name:
            raise HTTPException(status_code=400, detail="Role name is required")
        user.role_name = role_name
    elif payload.role is not None:
        user.role_name = auth_users_svc.default_role_name(user.role)

    user.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(user)
    return {
        "ok": True,
        "message": f"User '{user.username}' updated successfully",
        "user": auth_users_svc.user_to_dict(user),
    }


@app.post("/api/users/{user_id}/password")
def update_platform_user_password(
    user_id: str,
    payload: PasswordUpdateRequest,
    db: Session = Depends(get_db),
):
    """Set a new password for a platform user."""
    user = auth_users_svc.get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    password = str(payload.password or "")
    if not password.strip():
        raise HTTPException(status_code=400, detail="Password is required")

    user.password_hash = auth_users_svc.hash_password(password)
    user.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(user)
    return {
        "ok": True,
        "message": f"Password updated for '{user.username}'",
        "user": auth_users_svc.user_to_dict(user),
    }


@app.delete("/api/users/{user_id}")
def delete_platform_user(user_id: str, db: Session = Depends(get_db)):
    """Delete a platform user (keeps at least one account)."""
    user = auth_users_svc.get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    total = db.query(PlatformUser).count()
    if total <= 1:
        raise HTTPException(status_code=400, detail="At least one user must remain in the system")

    username = user.username
    db.delete(user)
    db.commit()
    return {"ok": True, "message": f"User '{username}' deleted successfully"}


@app.post("/api/jobs/stale-check")
def run_stale_job_check(dry_run: bool = False, db: Session = Depends(get_db)):
    """
    Run the stale-job detector immediately.
    Set dry_run=true to report candidates without marking jobs failed.
    """
    from app.stale_job_detector import get_detector_status, scan_and_fail_stale_jobs

    result = scan_and_fail_stale_jobs(db, dry_run=bool(dry_run))
    return {
        "ok": True,
        "dry_run": bool(dry_run),
        "scanned_running": result.scanned_running,
        "scanned_pending": result.scanned_pending,
        "skipped_grace": result.skipped_grace,
        "failed": [
            {
                "job_id": a.job_id,
                "job_type": a.job_type,
                "previous_status": a.previous_status,
                "idle_minutes": round(a.idle_minutes, 1),
                "threshold_minutes": a.threshold_minutes,
                "last_activity_at": a.last_activity_at,
                "reason": a.reason,
            }
            for a in result.failed
        ],
        "detector": get_detector_status(db),
    }


@app.get("/api/sentinel/self-check")
def sentinel_self_check():
    """
    Tiny Step-1 readiness check (no network calls).
    Verifies local dependencies and basic filesystem/credential presence.
    """
    from app.services.hls_download import self_check_step1

    return self_check_step1()


def _data_base_dir() -> Path:
    """
    Resolve the shared data volume root (Docker: /app/data).

    Preference order:
    DATA_BASE_DIR → BALI_BASE_DIR → settings → /app/data.
    Relative paths are resolved against the project root.
    Fallback: project_root/data (standard local layout).
    """
    import os

    root = _project_root_dir()
    raw = (
        os.environ.get("DATA_BASE_DIR")
        or os.environ.get("BALI_BASE_DIR")
        or getattr(settings, "DATA_BASE_DIR", None)
        or getattr(settings, "BALI_BASE_DIR", None)
        or "/app/data"
    )
    p = Path(str(raw))
    if not p.is_absolute():
        p = root / p
    p = p.resolve()
    if not p.exists() and (root / "data").exists():
        return (root / "data").resolve()
    return p


def _sentinel_downloads_base() -> Path:
    """
    Base directory for sentinel downloads.
    Uses WORKDIR_SENTINEL, then SENTINEL_DOWNLOADS_DIR, then BALI_BASE_DIR/intermediary/sentinel_downloads.
    Relative paths are resolved against the project root.
    Fallback: project_root/data/intermediary/sentinel_downloads (standard local layout).
    """
    import os

    root = _project_root_dir()
    raw = (
        os.environ.get("WORKDIR_SENTINEL")
        or getattr(settings, "SENTINEL_DOWNLOADS_DIR", None)
        or str(Path(getattr(settings, "BALI_BASE_DIR", "/app/data")) / "intermediary" / "sentinel_downloads")
    )
    p = Path(raw)
    if not p.is_absolute():
        p = root / p
    p = p.resolve()
    if not p.exists() and (root / "data" / "intermediary" / "sentinel_downloads").exists():
        return (root / "data" / "intermediary" / "sentinel_downloads").resolve()
    if not p.exists() and (root / "data" / "sentinel_downloads").exists():
        return (root / "data" / "sentinel_downloads").resolve()
    return p


_DATA_DIR_DESCRIPTIONS = {
    "boundaries": "AOI / admin boundaries",
    "intermediary": "Step 1–4 working data (downloads, mosaics, indices)",
    "results": "Inference / phenology outputs",
    "reference": "Stable models, pairs index, district fractions, training samples",
    "logs": "Processing logs",
    # Nested / legacy names (shown when browsing into intermediary or legacy flat layout)
    "sentinel_downloads": "Satellite downloads",
    "ndvi": "NDVI indices",
    "lswi": "LSWI indices",
    "training": "Training samples & models",
    "mosaic_imageries": "Mosaic imagery",
    "merged_L30_S30": "Merged L30/S30 stacks",
    "S1A": "Sentinel-1A products",
    "S30": "HLS S30 optical",
    "L30": "HLS L30 optical",
    "s2_l2a_ndvi": "Sentinel-2 L2A NDVI/LSWI",
    "model": "XGB rice models",
}


def _dir_total_size_bytes(path: Path) -> int:
    """Sum size of all non-hidden files beneath a directory (recursive)."""
    total = 0
    try:
        for root, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in files:
                if name.startswith("."):
                    continue
                try:
                    total += (Path(root) / name).stat().st_size
                except OSError:
                    continue
    except OSError:
        return total
    return total


def _resolve_data_rel_path(rel: str) -> tuple[Path, Path, str]:
    """Resolve a relative path under the data volume; raises HTTPException on failure."""
    base = _data_base_dir()
    base_resolved = base.resolve()
    rel_clean = str(rel or "").strip().lstrip("./")
    if not rel_clean:
        raise HTTPException(status_code=400, detail="path is required")
    full = (base / rel_clean).resolve()
    try:
        full.relative_to(base_resolved)
    except ValueError:
        raise HTTPException(status_code=403, detail="Path escapes base directory")
    if not full.exists():
        raise HTTPException(status_code=404, detail="Path not found")
    return base_resolved, full, rel_clean


def _build_data_zip(paths: List[str]) -> Path:
    """Build a zip archive for one or more relative paths under the data volume."""
    if not paths:
        raise HTTPException(status_code=400, detail="paths list is required")

    tmp_dir = Path(tempfile.mkdtemp(prefix="data_export_"))
    zip_path = tmp_dir / "data_export.zip"
    seen_arc: set[str] = set()

    try:
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for raw in paths:
                _, full, rel_clean = _resolve_data_rel_path(raw)
                prefix = rel_clean if full.is_dir() else rel_clean
                if full.is_file():
                    arcname = rel_clean
                    if arcname in seen_arc:
                        continue
                    seen_arc.add(arcname)
                    zf.write(full, arcname=arcname)
                else:
                    for root, dirs, files in os.walk(full):
                        dirs[:] = [d for d in dirs if not d.startswith(".")]
                        for name in files:
                            if name.startswith("."):
                                continue
                            fp = Path(root) / name
                            rel_in = fp.relative_to(full).as_posix()
                            arcname = f"{rel_clean}/{rel_in}"
                            if arcname in seen_arc:
                                continue
                            seen_arc.add(arcname)
                            try:
                                zf.write(fp, arcname=arcname)
                            except OSError:
                                continue
    except HTTPException:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    except Exception as e:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=f"Failed to build zip: {e}")

    if not zip_path.exists() or zip_path.stat().st_size == 0:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise HTTPException(status_code=404, detail="No files found to download")

    return zip_path


class DataPathsRequest(BaseModel):
    paths: List[str] = Field(..., min_length=1)


@app.get("/api/data")
def list_data_dir(path: str = ""):
    """
    List contents of the shared data directory (default /app/data inside the API container).

    path: relative path under the base (e.g. \"results/inference\").
    Returns { base_dir, exists, path, items: [{ name, type, is_dir, path, size_bytes?, description? }] }.
    Directories include size_bytes as the recursive total of all files beneath them.
    """
    base = _data_base_dir()
    if not base.exists():
        return {"base_dir": str(base), "exists": False, "path": path or "", "items": []}

    base_resolved = base.resolve()
    rel = (path or "").strip().lstrip("./")
    full = (base / rel).resolve() if rel else base_resolved
    try:
        full.relative_to(base_resolved)
    except ValueError:
        raise HTTPException(status_code=403, detail="Path escapes base directory")

    if not full.exists():
        return {"base_dir": str(base), "exists": False, "path": rel, "items": []}
    if not full.is_dir():
        raise HTTPException(status_code=400, detail="Path is not a directory")

    items = []
    for p in sorted(full.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        if p.name.startswith("."):
            continue
        item_rel = str(p.relative_to(base_resolved))
        is_dir = p.is_dir()
        entry: Dict[str, Any] = {
            "name": p.name,
            "type": "dir" if is_dir else "file",
            "is_dir": is_dir,
            "path": item_rel,
        }
        desc = _DATA_DIR_DESCRIPTIONS.get(p.name)
        if desc:
            entry["description"] = desc
        if is_dir:
            entry["size_bytes"] = _dir_total_size_bytes(p)
        elif p.is_file():
            try:
                entry["size_bytes"] = p.stat().st_size
            except OSError:
                entry["size_bytes"] = 0
        items.append(entry)
    return {"base_dir": str(base), "exists": True, "path": rel, "items": items}


@app.delete("/api/data", status_code=204)
def delete_data_path(path: str = ""):
    """
    Delete a file or directory under the shared data volume (Docker /app/data).

    path: relative path under the base (required). Refuses to delete the base itself.
    """
    if not path or not str(path).strip():
        raise HTTPException(status_code=400, detail="path query parameter required")

    base = _data_base_dir()
    base_resolved = base.resolve()
    rel = str(path).strip().lstrip("./")
    full = (base / rel).resolve()
    try:
        full.relative_to(base_resolved)
    except ValueError:
        raise HTTPException(status_code=403, detail="Path escapes base directory")

    if full == base_resolved:
        raise HTTPException(status_code=400, detail="Cannot delete the data base directory")
    if not full.exists():
        raise HTTPException(status_code=404, detail="Path not found")

    try:
        if full.is_dir():
            shutil.rmtree(full)
        else:
            full.unlink()
    except OSError as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/data/download")
def download_data_path(background_tasks: BackgroundTasks, path: str = ""):
    """
    Download a single file or folder under the data volume.
    Folders are delivered as a zip archive.
    """
    _, full, rel_clean = _resolve_data_rel_path(path)

    if full.is_file():
        return FileResponse(
            path=str(full),
            media_type="application/octet-stream",
            filename=full.name,
        )

    zip_path = _build_data_zip([rel_clean])
    tmp_dir = zip_path.parent
    background_tasks.add_task(shutil.rmtree, str(tmp_dir), True)
    safe_name = rel_clean.replace("/", "_") or "folder"
    return FileResponse(
        path=str(zip_path),
        media_type="application/zip",
        filename=f"{safe_name}.zip",
    )


@app.post("/api/data/download")
def download_data_paths(payload: DataPathsRequest, background_tasks: BackgroundTasks):
    """
    Download multiple files/folders as a single zip archive.
  """
    paths = [str(p).strip() for p in payload.paths if str(p).strip()]
    if not paths:
        raise HTTPException(status_code=400, detail="paths list is required")

    if len(paths) == 1:
        _, full, rel_clean = _resolve_data_rel_path(paths[0])
        if full.is_file():
            return FileResponse(
                path=str(full),
                media_type="application/octet-stream",
                filename=full.name,
            )

    zip_path = _build_data_zip(paths)
    tmp_dir = zip_path.parent
    background_tasks.add_task(shutil.rmtree, str(tmp_dir), True)
    stamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    return FileResponse(
        path=str(zip_path),
        media_type="application/zip",
        filename=f"data_export_{stamp}.zip",
    )


@app.post("/api/data/delete-bulk")
def delete_data_paths_bulk(payload: DataPathsRequest):
    """Delete multiple files or folders under the data volume."""
    paths = [str(p).strip() for p in payload.paths if str(p).strip()]
    if not paths:
        raise HTTPException(status_code=400, detail="paths list is required")

    base = _data_base_dir()
    base_resolved = base.resolve()
    deleted: List[str] = []
    errors: List[str] = []

    for raw in paths:
        try:
            _, full, rel_clean = _resolve_data_rel_path(raw)
            if full == base_resolved:
                errors.append(f"{rel_clean}: cannot delete data base directory")
                continue
            if full.is_dir():
                shutil.rmtree(full)
            else:
                full.unlink()
            deleted.append(rel_clean)
        except HTTPException as e:
            errors.append(f"{raw}: {e.detail}")
        except OSError as e:
            errors.append(f"{raw}: {e}")

    if not deleted:
        raise HTTPException(
            status_code=400,
            detail=errors[0] if errors else "Nothing was deleted",
        )

    return {
        "ok": True,
        "deleted": deleted,
        "errors": errors,
        "message": f"Deleted {len(deleted)} item(s)" + (f"; {len(errors)} failed" if errors else ""),
    }


@app.post("/api/data/cleanup-intermediates")
def cleanup_pipeline_intermediates(db: Session = Depends(get_db)):
    """
    Purge Step 1–4 intermediate data (downloads, mosaics, indices, shards, local results).

    Preserves GeoServer WMS / PostGIS published layers, plus boundaries/, training/, and logs/.
    """
    from app.services.storage_cleanup import cleanup_pipeline_intermediates as _cleanup

    try:
        return _cleanup(db_session=db, clear_db_records=True)
    except Exception as e:
        logger.exception("Intermediate cleanup failed")
        raise HTTPException(status_code=500, detail=f"Cleanup failed: {e}") from e


@app.get("/api/geoserver/test")
def geoserver_test():
    """Test GeoServer connectivity and workspace presence."""
    from app.services.geoserver import GeoServerClient

    client = GeoServerClient()
    workspace = client.workspace or "rice_monitoring"
    try:
        ok = client.workspace_exists(workspace)
        return {
            "ok": bool(ok),
            "workspace": workspace,
            "base_url": client.base_url,
            "wms_url": client.public_wms_url(workspace),
            "message": "GeoServer reachable" if ok else f"Workspace '{workspace}' not found",
        }
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"GeoServer unreachable: {e}")


@app.get("/api/geoserver/layers")
def geoserver_list_layers(workspace: Optional[str] = None):
    """
    List layers published in a GeoServer workspace (default: rice_monitoring).

    Used by the WMS Layer Viewer to populate the Selected Layer dropdown and
    auto-render overlays on the deck.gl map.
    """
    from app.services.geoserver import GeoServerClient

    client = GeoServerClient()
    ws = (workspace or client.workspace or "rice_monitoring").strip() or "rice_monitoring"
    try:
        layers = client.list_layers(ws)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Failed to list GeoServer layers: {e}")

    enabled = [ly for ly in layers if ly.get("enabled", True)]
    return {
        "workspace": ws,
        "wms_url": client.public_wms_url(ws),
        "wms_path": f"/geoserver/{ws}/wms",
        "count": len(enabled),
        "layers": enabled,
    }


@app.get("/api/sentinel_downloads")
def list_sentinel_downloads(path: str = ""):
    """
    List contents of the sentinel downloads directory.
    path: relative path under the base (e.g. "hlss30/2024").
    Returns { base_dir, items: [{ name, type: "dir"|"file", path }] }.
    """
    base = _sentinel_downloads_base()
    if not base.exists():
        return {"base_dir": str(base), "items": []}

    base_resolved = base.resolve()
    full = (base / path).resolve()
    try:
        full.relative_to(base_resolved)
    except ValueError:
        raise HTTPException(status_code=403, detail="Path escapes base directory")

    if not full.exists():
        return {"base_dir": str(base), "items": []}
    if not full.is_dir():
        raise HTTPException(status_code=400, detail="Path is not a directory")

    items = []
    for p in sorted(full.iterdir()):
        rel = str(p.relative_to(base_resolved))
        is_dir = p.is_dir()
        entry = {
            "name": p.name,
            "type": "dir" if is_dir else "file",
            "is_dir": is_dir,
            "path": rel,
        }
        if not is_dir and p.is_file():
            try:
                entry["size_bytes"] = p.stat().st_size
            except OSError:
                entry["size_bytes"] = 0
        items.append(entry)
    return {"base_dir": str(base), "items": items}


@app.delete("/api/sentinel_downloads", status_code=204)
def delete_sentinel_downloads(path: str = ""):
    """
    Delete a file or directory under the sentinel downloads base.
    path: relative path (required).
    """
    import shutil

    if not path or not path.strip():
        raise HTTPException(status_code=400, detail="path query parameter required")

    base = _sentinel_downloads_base()
    base_resolved = base.resolve()
    full = (base / path).resolve()
    try:
        full.relative_to(base_resolved)
    except ValueError:
        raise HTTPException(status_code=403, detail="Path escapes base directory")
    if not full.exists():
        raise HTTPException(status_code=404, detail="Path not found")

    try:
        if full.is_dir():
            shutil.rmtree(full)
        else:
            full.unlink()
    except OSError as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/jobs", response_model=JobResponse, status_code=201)
def create_job(
    job: JobCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """Create and execute a new job"""
    orchestrator = PipelineOrchestrator(db)
    cfg = dict(job.config or {})
    if job.resume_from_job_id is not None and "resume_from_job_id" not in cfg:
        cfg["resume_from_job_id"] = int(job.resume_from_job_id)
    if job.resume_from_pipeline_id is not None and "resume_from_pipeline_id" not in cfg:
        cfg["resume_from_pipeline_id"] = int(job.resume_from_pipeline_id)
    if "reuse_previous" not in cfg:
        cfg["reuse_previous"] = bool(job.reuse_previous if job.reuse_previous is not None else True)

    job_obj = orchestrator.create_job(job.job_type, cfg, pipeline_id=job.pipeline_id)
    
    def run_job_background(job_id: int, job_type: str, config: Dict[str, Any]):
        """Run job in background with a fresh DB session (request session may be closed)."""
        if SessionLocal is None:
            return
        bg_db = SessionLocal()
        try:
            orch = PipelineOrchestrator(bg_db)
            job_row = bg_db.query(Job).filter(Job.id == job_id).first()
            if not job_row:
                return

            if job_type == "sentinel_download":
                orch.execute_sentinel_download(job_row, config)
            elif job_type == "rs_preprocessing":
                orch.execute_rs_preprocessing(job_row, config)
            elif job_type == "rice_training":
                orch.execute_rice_training(job_row, config)
            elif job_type == "rice_inference":
                orch.execute_rice_inference(job_row, config)
            elif job_type == "geoserver_publish":
                orch.execute_geoserver_publish(job_row, config)
            else:
                job_row.status = JobStatus.FAILED
                job_row.error_message = f"Unknown job type: {job_type}"
                job_row.completed_at = datetime.utcnow()
                bg_db.commit()
        finally:
            bg_db.close()

    # Execute in background based on job type
    if job.job_type not in ["sentinel_download", "rs_preprocessing", "rice_training", "rice_inference", "geoserver_publish"]:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown job type: {job.job_type}. Supported types: sentinel_download, rs_preprocessing, rice_training, rice_inference, geoserver_publish"
        )

    enqueued = False
    try:
        from app.redis_client import get_queue
        from app.rq_tasks import enqueue_kwargs, run_job_task

        queue_map = {
            "sentinel_download": "sentinel_download",
            "sentinel_process": "sentinel_download",
            "rs_preprocessing": "rs_preprocessing",
            "rice_training": "rice_training",
            "rice_inference": "rice_inference",
            "geoserver_publish": "default",
        }
        qname = queue_map.get(job.job_type, "default")
        q = get_queue(qname)
        rq_job = q.enqueue(
            run_job_task,
            int(job_obj.id),
            str(job.job_type),
            cfg,
            **enqueue_kwargs(),
        )
        md = dict(job_obj.job_metadata or {})
        md["rq_job_id"] = str(rq_job.id)
        md["rq_queue"] = qname
        job_obj.job_metadata = md
        db.commit()
        enqueued = True
    except Exception:
        enqueued = False

    if not enqueued:
        background_tasks.add_task(run_job_background, job_obj.id, job.job_type, cfg)
    
    return job_obj


@app.get("/api/jobs/{job_id}", response_model=JobResponse)
def get_job(job_id: int, db: Session = Depends(get_db)):
    """Get job status by ID"""
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@app.get("/api/jobs", response_model=List[JobResponse])
def list_jobs(
    skip: int = 0, 
    limit: int = 100,
    job_type: Optional[str] = None,
    status: Optional[str] = None,
    db: Session = Depends(get_db)
):
    """List all jobs with optional filtering"""
    query = db.query(Job)
    
    if job_type:
        query = query.filter(Job.job_type == job_type)
    if status:
        try:
            status_enum = JobStatus[status.upper()]
            query = query.filter(Job.status == status_enum)
        except KeyError:
            raise HTTPException(status_code=400, detail=f"Invalid status: {status}")
    
    jobs = query.order_by(Job.created_at.desc()).offset(skip).limit(limit).all()
    return jobs


@app.get("/api/jobs/{job_id}/logs", response_model=List[LogEntryResponse])
def get_job_logs(
    job_id: int,
    level: Optional[str] = None,
    limit: int = 1000,
    db: Session = Depends(get_db)
):
    """Get logs for a specific job"""
    # Verify job exists
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    
    query = db.query(LogEntry).filter(LogEntry.job_id == job_id)
    
    if level:
        try:
            from app.database import LogLevel
            level_enum = LogLevel[level.upper()]
            query = query.filter(LogEntry.level == level_enum)
        except KeyError:
            raise HTTPException(status_code=400, detail=f"Invalid log level: {level}")
    
    logs = query.order_by(LogEntry.timestamp.desc()).limit(limit).all()
    return logs


@app.delete("/api/jobs/{job_id}", status_code=204)
def cancel_job(job_id: int, db: Session = Depends(get_db)):
    """Cancel a pending or running job"""
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    
    if job.status in [JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED]:
        raise HTTPException(
            status_code=400, 
            detail=f"Cannot cancel job with status: {job.status.value}"
        )
    
    job.status = JobStatus.CANCELLED
    job.completed_at = datetime.utcnow()
    db.commit()
    
    return None


@app.post("/api/pipelines", response_model=PipelineResponse, status_code=201)
def create_pipeline(
    pipeline: PipelineCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """Create and execute a full pipeline"""
    # Create pipeline record (will be updated by background task)
    pipeline_obj = PipelineExecution(
        pipeline_name=pipeline.name,
        status=JobStatus.PENDING,
        steps=pipeline.steps
    )
    db.add(pipeline_obj)
    db.commit()
    db.refresh(pipeline_obj)

    def run_pipeline_background(pipeline_id: int, pipeline_config: Dict[str, Any]):
        if SessionLocal is None:
            return
        _load_config_vars_from_db_into_environ()
        bg_db = SessionLocal()
        try:
            orch = PipelineOrchestrator(bg_db)
            orch.execute_full_pipeline_existing(pipeline_id, pipeline_config)
        finally:
            bg_db.close()

    # Execute pipeline in background (against the SAME pipeline row)
    background_tasks.add_task(run_pipeline_background, pipeline_obj.id, pipeline.dict())

    return pipeline_obj


@app.post("/api/pipelines/master", response_model=PipelineResponse, status_code=201)
def start_master_pipeline(
    req: MasterPipelineRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """
    Start the end-to-end master pipeline:
    - Sentinel download (sentinel_toolkit)
    - RS preprocessing (rs-mapper)
    - Rice ML (rice-mapper) training(optional) + inference

    When schedule_from_this_run=true (default), a successful completion writes the
    sync checkpoint and reschedules next cron to last_success + Sync Cadence.
    """
    global _master_cron_armed
    if not settings.MASTER_PIPELINE_CRON_ENABLED:
        raise HTTPException(status_code=400, detail="Enable cron job (auto-run) before running master pipeline")
    _ensure_master_scheduler_running()

    schedule_from_this_run = bool(getattr(req, "schedule_from_this_run", True))
    if schedule_from_this_run:
        master_schedule_svc.set_cron_armed(db, True)
        _master_cron_armed = True

    steps = _build_master_steps(req)
    sync_scope = master_schedule_svc.build_sync_scope_from_request(req)
    # Prefer resolved years/months from the built Step 1 config
    for st in steps:
        if isinstance(st, dict) and str(st.get("type") or "") == "sentinel_download":
            cfg = st.get("config") or {}
            ys = cfg.get("years") or cfg.get("YEARS")
            ms = cfg.get("months") or cfg.get("MONTHS")
            if ys:
                try:
                    sync_scope["years"] = [int(x) for x in (ys if isinstance(ys, list) else [ys])]
                except Exception:
                    pass
            if ms:
                try:
                    sync_scope["months"] = [int(x) for x in (ms if isinstance(ms, list) else [ms])]
                except Exception:
                    pass
            coll = cfg.get("collection") or cfg.get("COLLECTION")
            if coll:
                if isinstance(coll, list):
                    sync_scope["collection"] = [str(c) for c in coll]
                elif isinstance(coll, str):
                    sync_scope["collection"] = [c.strip() for c in coll.split(",") if c.strip()]
            break
    # Keep frequency / cadence preference from the request (Sync Cadence)
    try:
        sync_scope["frequency"] = int(req.frequency)
    except Exception:
        pass

    pipeline_obj = PipelineExecution(
        pipeline_name="master_pipeline",
        status=JobStatus.PENDING,
        steps=steps,
        current_step=0,
    )
    db.add(pipeline_obj)
    db.commit()
    db.refresh(pipeline_obj)

    def run_pipeline_background(pipeline_id: int, pipeline_config: Dict[str, Any]):
        if SessionLocal is None:
            return
        _load_config_vars_from_db_into_environ()
        bg_db = SessionLocal()
        try:
            orch = PipelineOrchestrator(bg_db)
            orch.execute_full_pipeline_existing(pipeline_id, pipeline_config)
        finally:
            bg_db.close()

    background_tasks.add_task(
        run_pipeline_background,
        pipeline_obj.id,
        {
            "name": "master_pipeline",
            "steps": steps,
            "cleanup_raw": bool(req.cleanup_raw),
            "cleanup_after_publish": bool(req.cleanup_after_publish),
            "schedule_from_this_run": schedule_from_this_run,
            "sync_scope": sync_scope,
        },
    )

    return pipeline_obj


def _results_dir_for(dataset_name: str) -> Path:
    base_dir = os.environ.get("BALI_BASE_DIR")
    root = Path(base_dir) if base_dir else Path(settings.BALI_BASE_DIR)
    return root / "results" / dataset_name


def _list_results_outputs(dataset_name: str) -> Dict[str, Any]:
    target_dir = _results_dir_for(dataset_name)
    if not target_dir.exists():
        return {"base_dir": str(target_dir), "exists": False, "items": []}

    items: List[Dict[str, Any]] = []
    for p in sorted(target_dir.rglob("*")):
        if p.name.startswith("."):
            continue
        try:
            st = p.stat()
            created_ts = getattr(st, "st_birthtime", None)
            if created_ts is None:
                # Fallback for platforms/filesystems without birthtime support.
                created_ts = st.st_ctime
            items.append(
                {
                    "path": str(p.relative_to(target_dir)),
                    "is_dir": p.is_dir(),
                    "size_bytes": None if p.is_dir() else st.st_size,
                    "created_at": datetime.fromtimestamp(created_ts).isoformat(),
                    "modified_at": datetime.fromtimestamp(st.st_mtime).isoformat(),
                }
            )
        except Exception:
            continue

    return {"base_dir": str(target_dir), "exists": True, "items": items}


@app.get("/api/results/inference")
def list_inference_outputs():
    """List inference outputs (typically under $BALI_BASE_DIR/results/inference)."""
    return _list_results_outputs("inference")


@app.get("/api/results/phenology")
def list_phenology_outputs():
    """List phenology outputs (typically under $BALI_BASE_DIR/results/phenology)."""
    return _list_results_outputs("phenology")


def _list_phenology_tables(db: Session) -> List[str]:
    rows = db.execute(
        text(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
              AND table_type = 'BASE TABLE'
              AND table_name LIKE :pattern
            ORDER BY table_name
            """
        ),
        {"pattern": "%_phenology_%"},
    ).fetchall()
    return [str(r[0]) for r in rows]


def _safe_table_ident(table_name: str) -> str:
    name = str(table_name or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_]+", name):
        raise HTTPException(status_code=400, detail="Invalid table_name format")
    return name


@app.get("/api/results/phenology/table-preview")
def preview_phenology_table(
    table_name: Optional[str] = None,
    sample_limit: int = 10,
    db: Session = Depends(get_db),
):
    """
    Quick SQL-free validation endpoint for phenology polygon tables.

    Returns:
    - available phenology table names
    - aggregated counts by class/class_name
    - a small sample of polygon features (GeoJSON geometry)
    """
    tables = _list_phenology_tables(db)
    if not tables:
        return {
            "table_name": None,
            "available_tables": [],
            "aggregates": [],
            "sample_polygons": [],
        }

    selected = _safe_table_ident(table_name) if table_name else tables[-1]
    if selected not in tables:
        raise HTTPException(status_code=404, detail=f"Phenology table not found: {selected}")

    lim = max(1, min(int(sample_limit), 100))
    quoted = f'"{selected}"'

    aggregates_q = text(
        f"""
        SELECT
            class,
            COALESCE(class_name, 'unknown') AS class_name,
            COUNT(*)::bigint AS polygon_count
        FROM public.{quoted}
        GROUP BY class, COALESCE(class_name, 'unknown')
        ORDER BY class
        """
    )
    sample_q = text(
        f"""
        SELECT
            polygon_id,
            pipeline_id_date,
            layer_name,
            date,
            class,
            COALESCE(class_name, 'unknown') AS class_name,
            ST_AsGeoJSON(geom)::text AS geometry_geojson
        FROM public.{quoted}
        ORDER BY
            date DESC NULLS LAST,
            pipeline_id_date DESC,
            polygon_id ASC
        LIMIT :lim
        """
    )

    agg_rows = db.execute(aggregates_q).mappings().all()
    sample_rows = db.execute(sample_q, {"lim": lim}).mappings().all()

    features: List[Dict[str, Any]] = []
    for row in sample_rows:
        geom_raw = row.get("geometry_geojson")
        geom = None
        if geom_raw:
            try:
                geom = json.loads(str(geom_raw))
            except Exception:
                geom = None
        features.append(
            {
                "polygon_id": int(row["polygon_id"]) if row.get("polygon_id") is not None else None,
                "pipeline_id_date": row.get("pipeline_id_date"),
                "layer_name": row.get("layer_name"),
                "date": str(row.get("date")) if row.get("date") is not None else None,
                "class": int(row["class"]) if row.get("class") is not None else None,
                "class_name": row.get("class_name"),
                "geometry": geom,
            }
        )

    return {
        "table_name": selected,
        "available_tables": tables,
        "aggregates": [
            {
                "class": int(r["class"]) if r.get("class") is not None else None,
                "class_name": r.get("class_name"),
                "polygon_count": int(r["polygon_count"]),
            }
            for r in agg_rows
        ],
        "sample_polygons": features,
    }


@app.get("/api/results/phenology/classification-preview")
def preview_phenology_classification(
    file_name: Optional[str] = None,
    sample_limit: int = 20,
):
    """
    Preview explainable phenology classification parquet outputs.

    Returns per-pixel class_name, confidence_score, temporal attribution,
    and supporting_observations JSON for traceability.
    """
    import pandas as pd

    phenology_dir = _results_dir_for("phenology")
    if not phenology_dir.exists():
        return {"exists": False, "items": [], "sample": []}

    candidates = sorted(phenology_dir.glob("*_classification.parquet"))
    if not candidates:
        return {
            "exists": True,
            "base_dir": str(phenology_dir),
            "available_files": [],
            "sample": [],
        }

    selected = Path(file_name) if file_name else candidates[-1]
    if not selected.is_absolute():
        selected = phenology_dir / selected.name
    if not selected.exists() or selected.suffix != ".parquet":
        raise HTTPException(status_code=404, detail=f"Classification parquet not found: {selected.name}")

    lim = max(1, min(int(sample_limit), 500))
    df = pd.read_parquet(selected)
    cols = [
        c
        for c in (
            "pixel_id",
            "class_name",
            "confidence_score",
            "start_date",
            "peak_date",
            "end_date",
            "phenology_stage",
            "supporting_observations",
        )
        if c in df.columns
    ]
    sample = df[cols].head(lim).to_dict(orient="records") if cols else []

    aggregates = []
    if "class_name" in df.columns:
        counts = df["class_name"].value_counts(dropna=False)
        aggregates = [{"class_name": str(k), "pixel_count": int(v)} for k, v in counts.items()]

    return {
        "exists": True,
        "base_dir": str(phenology_dir),
        "file": str(selected.relative_to(phenology_dir)),
        "available_files": [p.name for p in candidates],
        "row_count": int(len(df)),
        "aggregates": aggregates,
        "sample": sample,
    }


@app.delete("/api/results/inference", status_code=200)
def delete_inference_outputs():
    """Delete all files and directories under results/inference"""
    import os
    import shutil

    base_dir = os.environ.get("BALI_BASE_DIR")
    if base_dir:
        inference_dir = Path(base_dir) / "results" / "inference"
    else:
        # Fallback: project data directory
        inference_dir = Path(settings.BALI_BASE_DIR) / "results" / "inference"

    if not inference_dir.exists():
        return {
            "message": "Inference directory does not exist",
            "deleted": False,
            "base_dir": str(inference_dir)
        }

    try:
        # Delete all contents of the inference directory
        deleted_count = 0
        deleted_size = 0
        
        for item_path in inference_dir.iterdir():
            if item_path.name.startswith("."):
                continue
            try:
                if item_path.is_dir():
                    # Calculate size before deletion
                    for file_path in item_path.rglob("*"):
                        if file_path.is_file():
                            deleted_size += file_path.stat().st_size
                    shutil.rmtree(item_path)
                    deleted_count += 1
                else:
                    deleted_size += item_path.stat().st_size
                    item_path.unlink()
                    deleted_count += 1
            except Exception as e:
                # Log but continue with other files
                print(f"Error deleting {item_path}: {e}")
                continue

        return {
            "message": f"Successfully deleted {deleted_count} items ({deleted_size / (1024*1024):.2f} MB)",
            "deleted": True,
            "deleted_count": deleted_count,
            "deleted_size_bytes": deleted_size,
            "base_dir": str(inference_dir)
        }
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to delete inference outputs: {str(e)}"
        )


@app.get("/api/pipelines/{pipeline_id}", response_model=PipelineResponse)
def get_pipeline(pipeline_id: int, db: Session = Depends(get_db)):
    """Get pipeline status by ID"""
    pipeline = db.query(PipelineExecution).filter(PipelineExecution.id == pipeline_id).first()
    if not pipeline:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    return pipeline


@app.get("/api/pipelines", response_model=List[PipelineResponse])
def list_pipelines(
    skip: int = 0,
    limit: int = 100,
    status: Optional[str] = None,
    db: Session = Depends(get_db)
):
    """List all pipelines with optional filtering"""
    query = db.query(PipelineExecution)
    
    if status:
        try:
            status_enum = JobStatus[status.upper()]
            query = query.filter(PipelineExecution.status == status_enum)
        except KeyError:
            raise HTTPException(status_code=400, detail=f"Invalid status: {status}")
    
    pipelines = query.order_by(PipelineExecution.created_at.desc()).offset(skip).limit(limit).all()
    return pipelines


@app.post("/api/pipelines/{pipeline_id}/cancel")
def cancel_pipeline(pipeline_id: int, db: Session = Depends(get_db)):
    """Cancel a pipeline and prevent remaining steps from running."""
    pipeline = db.query(PipelineExecution).filter(PipelineExecution.id == pipeline_id).first()
    if not pipeline:
        raise HTTPException(status_code=404, detail="Pipeline not found")

    if pipeline.status in [JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED]:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot cancel pipeline with status: {pipeline.status.value}"
        )

    pipeline.status = JobStatus.CANCELLED
    pipeline.completed_at = datetime.utcnow()

    pending_jobs = (
        db.query(Job)
        .filter(Job.pipeline_id == pipeline_id, Job.status == JobStatus.PENDING)
        .all()
    )
    for job in pending_jobs:
        job.status = JobStatus.CANCELLED
        job.completed_at = datetime.utcnow()

    db.commit()
    return {
        "ok": True,
        "message": f"Pipeline {pipeline_id} cancellation requested",
        "pipeline_id": int(pipeline_id),
        "cancelled_pending_jobs": len(pending_jobs),
    }


@app.get("/api/logs", response_model=List[LogEntryResponse])
def get_logs(
    module: Optional[str] = None,
    level: Optional[str] = None,
    job_id: Optional[int] = None,
    limit: int = 1000,
    skip: int = 0,
    db: Session = Depends(get_db)
):
    """Get logs with optional filtering"""
    query = db.query(LogEntry)
    
    if module:
        query = query.filter(LogEntry.module == module)
    if level:
        try:
            from app.database import LogLevel
            level_enum = LogLevel[level.upper()]
            query = query.filter(LogEntry.level == level_enum)
        except KeyError:
            raise HTTPException(status_code=400, detail=f"Invalid log level: {level}")
    if job_id:
        query = query.filter(LogEntry.job_id == job_id)
    
    logs = query.order_by(LogEntry.timestamp.desc()).offset(skip).limit(limit).all()
    return logs


# Environment Variable Management API
class EnvVarUpdate(BaseModel):
    key: str
    value: str


class EnvVarsResponse(BaseModel):
    variables: dict
    success: bool = True
    message: Optional[str] = None


@app.get("/api/config", response_model=EnvVarsResponse)
def get_config():
    """Get all environment variables (prefers Postgres config_vars; falls back to .env)."""
    import os

    env_vars: Dict[str, str] = {}

    # 1) Prefer DB-backed config vars if available
    try:
        if SessionLocal is not None:
            db = SessionLocal()
            try:
                rows = db.query(ConfigVar).all()
                for r in rows:
                    env_vars[r.key] = "" if r.value is None else str(r.value)
            finally:
                db.close()
    except Exception:
        # Non-fatal; fall back to .env parsing below
        pass

    # 2) Fallback to .env only if DB has no rows
    if not env_vars:
        env_file = _env_file_path()
        if env_file.exists():
            with open(env_file, "r") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, value = line.split("=", 1)
                    key = key.strip()
                    value = value.strip()
                    if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
                        value = value[1:-1]
                    env_vars[key] = value
    
    # Also include any environment variables that might be set but not in .env
    # This ensures we show all available variables
    for key in os.environ:
        if key not in env_vars:
            # Only include variables that look like our config vars
            if any(prefix in key.upper() for prefix in [
                'WORKDIR', 'DATA', 'BALI', 'GEOSTACK', 'HLS', 'POSTGRES', 
                'REDIS', 'RQ', 'LOG', 'SENTINEL', 'RICE', 'SUB_PROVINCE',
                'PROVINCE', 'SENSOR', 'FREQUENCY', 'INDEX', 'XGB',
                'CDSE', 'OPENEO', 'DOMAIN', 'NGINX',
                'PYTHON', 'BASE_ENV', 'REGENCIES', 'INFERENCE', 'GEOSERVER',
                'S1_DOWNLOAD', 'S2_DOWNLOAD',
            ]):
                env_vars[key] = os.environ[key]

    # Ensure model path is visible to UI even when DB rows exist but key is not persisted.
    if not env_vars.get("XGB_MODEL_PATH"):
        xgb_from_runtime = (
            os.environ.get("XGB_MODEL_PATH")
            or getattr(settings, "XGB_MODEL_PATH", "")
            or (getattr(settings, "model_extra", {}) or {}).get("XGB_MODEL_PATH", "")
            or ""
        )
        if str(xgb_from_runtime).strip():
            env_vars["XGB_MODEL_PATH"] = str(xgb_from_runtime).strip()

    # Ensure public access keys are present in DB-backed config so UI grouping can display them
    # even when users have only set values in .env.
    try:
        if SessionLocal is not None:
            seed_defaults = {
                "DOMAIN_NAME": "",
                "NGINX_PORT": "80",
                "XGB_MODEL_PATH": env_vars.get("XGB_MODEL_PATH", ""),
            }
            db = SessionLocal()
            try:
                changed = False
                for key, fallback in seed_defaults.items():
                    existing = db.query(ConfigVar).filter(ConfigVar.key == key).first()
                    if existing is not None:
                        continue
                    seed_value = env_vars.get(key, os.environ.get(key, fallback))
                    row = ConfigVar(key=key, value="" if seed_value is None else str(seed_value))
                    db.add(row)
                    env_vars[key] = "" if seed_value is None else str(seed_value)
                    changed = True
                if changed:
                    db.commit()
            finally:
                db.close()
    except Exception:
        # Non-fatal; return current merged values.
        pass
    
    return {"variables": env_vars}


@app.post("/api/config", response_model=EnvVarsResponse)
def update_config(updates: dict):
    """
    Update environment variables.

    Persists to:
    1) Postgres `config_vars`
    2) project `.env` file (so Docker / host baseline stays in sync)
    3) in-process `os.environ` (immediate effect for new runs)

    Pass `null` for a key to delete it from DB, `.env`, and `os.environ`.
    """
    import os

    if SessionLocal is None:
        raise HTTPException(status_code=500, detail="Database not configured; cannot persist config vars.")

    normalized: Dict[str, Any] = {}
    for raw_key, raw_val in (updates or {}).items():
        key = str(raw_key or "").strip()
        if not key or key.startswith("__"):
            continue
        normalized[key] = None if raw_val is None else str(raw_val)

    db = SessionLocal()
    try:
        for key, value in normalized.items():
            row = db.query(ConfigVar).filter(ConfigVar.key == key).first()
            if value is None:
                if row is not None:
                    db.delete(row)
                continue
            if row is None:
                db.add(ConfigVar(key=key, value=value))
            else:
                row.value = value
        db.commit()

        # Sync `.env` on disk (mounted at /app/.env in Docker)
        try:
            env_path = _upsert_env_file(normalized)
            env_note = f" and {env_path.name}"
        except Exception as env_err:
            logging.warning("Failed to write .env file: %s", env_err)
            env_note = " (database only; .env write failed)"

        # Update in-process environment so changes take effect without restart
        for key, value in normalized.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

        rows = db.query(ConfigVar).all()
        merged = {r.key: ("" if r.value is None else str(r.value)) for r in rows}
        return {
            "variables": merged,
            "success": True,
            "message": f"Configuration updated successfully (stored in database{env_note})",
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to update configuration: {str(e)}")
    finally:
        db.close()


def _default_training_samples_shp() -> Path:
    base_dir = os.environ.get("BALI_BASE_DIR", "/app/data")
    return Path(base_dir) / "reference" / "training" / "samples_rice_non_bali.shp"


def _resolve_training_samples_shp() -> Path:
    raw = os.environ.get("BALI_TRAIN_SAMPLES_SHP", "").strip()
    if not raw:
        return _default_training_samples_shp()
    p = Path(raw)
    if p.is_absolute():
        return p
    return _project_root_dir() / p


def _training_samples_base_dir() -> Path:
    base_dir = Path(os.environ.get("BALI_BASE_DIR", "/app/data"))
    modern = base_dir / "reference" / "training"
    legacy = base_dir / "training"
    return modern if modern.exists() or not legacy.exists() else legacy


def _list_training_samples_candidates() -> List[Path]:
    base = _training_samples_base_dir()
    if not base.exists():
        return []
    out: List[Path] = []
    try:
        # Keep this bounded and focused to training assets only.
        for p in base.rglob("*.shp"):
            if not p.is_file():
                continue
            if "__MACOSX" in p.parts or p.name.startswith("._"):
                continue
            out.append(p.resolve())
    except Exception:
        return []
    return out


def _safe_label_counts(gdf) -> Dict[str, int]:
    import pandas as pd

    if "value" in gdf.columns:
        s = pd.to_numeric(gdf["value"], errors="coerce")
    elif "class" in gdf.columns:
        raw = gdf["class"].astype(str).str.strip().str.lower()
        mapped = raw.map({"rice": 1, "ricearea": 1, "nonrice": 0, "non-rice": 0})
        s = pd.to_numeric(mapped, errors="coerce")
    else:
        return {}
    vc = s.dropna().astype(int).value_counts().to_dict()
    return {str(int(k)): int(v) for k, v in vc.items()}


def _json_safe_scalar(value: Any) -> Any:
    """Normalize scalars that are not JSON serializable (Timestamp/date/time-like, NaN)."""
    try:
        import pandas as pd
    except Exception:
        pd = None  # type: ignore

    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if pd is not None:
        # pandas Timestamp/NaT and similar extension scalars
        if isinstance(value, pd.Timestamp):
            return None if pd.isna(value) else value.to_pydatetime().isoformat()
        if isinstance(value, pd.Timedelta):
            return None if pd.isna(value) else str(value)
        try:
            if pd.isna(value):
                return None
        except Exception:
            pass
    # Convert numpy scalars (int64/float64/bool_) to plain Python types.
    try:
        return value.item()  # type: ignore[attr-defined]
    except Exception:
        return value


def _gdf_geojson_safe(gdf) -> Dict[str, Any]:
    """
    Convert GeoDataFrame to GeoJSON dict while sanitizing non-JSON column values
    (notably pandas Timestamp/NaT in attribute columns).
    """
    import pandas as pd

    safe = gdf.copy()
    geom_col = safe.geometry.name if getattr(safe, "geometry", None) is not None else "geometry"
    for col in safe.columns:
        if str(col) == str(geom_col):
            continue
        s = safe[col]
        if pd.api.types.is_datetime64_any_dtype(s):
            safe[col] = s.apply(lambda x: None if pd.isna(x) else pd.Timestamp(x).isoformat())
        elif pd.api.types.is_timedelta64_dtype(s):
            safe[col] = s.apply(lambda x: None if pd.isna(x) else str(x))
        else:
            safe[col] = s.apply(_json_safe_scalar)
    return json.loads(safe.to_json())


@app.get("/api/training-samples/preview")
def training_samples_preview():
    try:
        import geopandas as gpd
    except ImportError:
        raise HTTPException(status_code=500, detail="geopandas is required for sample preview")

    shp_path = _resolve_training_samples_shp()
    if not shp_path.exists():
        raise HTTPException(status_code=404, detail=f"Training samples shapefile not found: {shp_path}")

    try:
        gdf = gpd.read_file(shp_path)
        if gdf.crs is None:
            raise HTTPException(status_code=400, detail="Training samples shapefile has no CRS.")
        gdf_4326 = gdf.to_crs(epsg=4326)
        bounds = [float(x) for x in gdf.total_bounds.tolist()] if not gdf.empty else []
        label_counts = _safe_label_counts(gdf)
        has_label = ("value" in gdf.columns) or ("class" in gdf.columns)
        map_embed_url = None
        if len(bounds) == 4:
            minx, miny, maxx, maxy = bounds
            map_embed_url = (
                "https://www.openstreetmap.org/export/embed.html"
                f"?bbox={minx}%2C{miny}%2C{maxx}%2C{maxy}&layer=mapnik"
            )
        # Include vector layer payload so the UI can render a true map preview
        # with current training samples.
        geojson = _gdf_geojson_safe(gdf_4326)
        return {
            "path": str(shp_path),
            "exists": True,
            "count": int(len(gdf)),
            "columns": [str(c) for c in gdf.columns],
            "bounds": bounds,
            "label_counts": label_counts,
            "has_label_field": bool(has_label),
            "map_embed_url": map_embed_url,
            "geojson": geojson,
            "download_url": "/api/training-samples/download",
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to preview training samples: {e}")


@app.get("/api/training-samples/datasets")
def training_samples_datasets():
    current = _resolve_training_samples_shp().resolve()
    candidates = _list_training_samples_candidates()
    if current.exists() and current not in candidates:
        candidates.append(current)

    entries: List[Dict[str, Any]] = []
    for p in candidates:
        try:
            st = p.stat()
            entries.append(
                {
                    "path": str(p),
                    "name": p.stem,
                    "dir": str(p.parent),
                    "size_bytes": int(st.st_size),
                    "updated_at": datetime.utcfromtimestamp(st.st_mtime).isoformat() + "Z",
                    "is_current": bool(p == current),
                }
            )
        except Exception:
            continue

    entries.sort(
        key=lambda x: (
            0 if bool(x.get("is_current")) else 1,
            str(x.get("updated_at") or ""),
        ),
        reverse=False,
    )
    # Keep current first; others newest-first.
    if len(entries) > 1:
        current_entries = [e for e in entries if e.get("is_current")]
        other_entries = [e for e in entries if not e.get("is_current")]
        other_entries.sort(key=lambda e: str(e.get("updated_at") or ""), reverse=True)
        entries = current_entries + other_entries

    return {
        "base_dir": str(_training_samples_base_dir()),
        "current_path": str(current),
        "datasets": entries,
    }


@app.post("/api/training-samples/select")
def training_samples_select(req: TrainingSamplesSelectRequest):
    raw = str(req.path or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="path is required")
    target = Path(raw).resolve()
    if not target.exists() or not target.is_file() or target.suffix.lower() != ".shp":
        raise HTTPException(status_code=400, detail=f"Invalid shapefile path: {target}")

    allowed_root = _training_samples_base_dir().resolve()
    try:
        target.relative_to(allowed_root)
    except Exception:
        # For safety, only allow selecting datasets from training base dir.
        raise HTTPException(status_code=400, detail=f"Selected file must be under {allowed_root}")

    if SessionLocal is None:
        raise HTTPException(status_code=500, detail="Database not configured; cannot persist BALI_TRAIN_SAMPLES_SHP.")

    db = SessionLocal()
    try:
        key = "BALI_TRAIN_SAMPLES_SHP"
        row = db.query(ConfigVar).filter(ConfigVar.key == key).first()
        if row is None:
            row = ConfigVar(key=key, value=str(target))
            db.add(row)
        else:
            row.value = str(target)
        db.commit()
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to save config var: {e}")
    finally:
        db.close()

    os.environ["BALI_TRAIN_SAMPLES_SHP"] = str(target)
    try:
        from app.services import config_store

        config_store.refresh()
    except Exception:
        pass

    return {
        "success": True,
        "message": "Training samples source updated successfully.",
        "shp_path": str(target),
    }


@app.get("/api/training-samples/geojson")
def training_samples_geojson():
    try:
        import geopandas as gpd
    except ImportError:
        raise HTTPException(status_code=500, detail="geopandas is required for sample geojson export")

    shp_path = _resolve_training_samples_shp()
    if not shp_path.exists():
        raise HTTPException(status_code=404, detail=f"Training samples shapefile not found: {shp_path}")
    try:
        gdf = gpd.read_file(shp_path)
        if gdf.crs is None:
            raise HTTPException(status_code=400, detail="Training samples shapefile has no CRS.")
        gdf_4326 = gdf.to_crs(epsg=4326)
        return {"geojson": _gdf_geojson_safe(gdf_4326)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to export sample geojson: {e}")


@app.get("/api/training-samples/download")
def training_samples_download(background_tasks: BackgroundTasks):
    shp_path = _resolve_training_samples_shp()
    if not shp_path.exists():
        raise HTTPException(status_code=404, detail=f"Training samples shapefile not found: {shp_path}")

    stem = shp_path.stem
    parent = shp_path.parent
    sidecars = sorted([p for p in parent.glob(f"{stem}.*") if p.is_file()])
    if not sidecars:
        raise HTTPException(status_code=404, detail=f"No shapefile sidecar files found for: {shp_path}")

    tmp_dir = Path(tempfile.mkdtemp(prefix="samples_zip_"))
    zip_path = tmp_dir / f"{stem}.zip"
    try:
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fp in sidecars:
                zf.write(fp, arcname=fp.name)
    except Exception as e:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=f"Failed to prepare shapefile zip: {e}")

    background_tasks.add_task(shutil.rmtree, str(tmp_dir), True)
    return FileResponse(
        path=str(zip_path),
        media_type="application/zip",
        filename=zip_path.name,
    )


@app.post("/api/training-samples/upload")
async def training_samples_upload(file: UploadFile = File(...)):
    try:
        import geopandas as gpd
    except ImportError:
        raise HTTPException(status_code=500, detail="geopandas is required for shapefile upload")

    fname = str(file.filename or "").strip()
    if not fname.lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="Please upload a .zip file containing shapefile components.")

    with tempfile.TemporaryDirectory(prefix="samples_upload_") as td:
        zip_in = Path(td) / "upload.zip"
        with open(zip_in, "wb") as out:
            out.write(await file.read())

        extract_dir = Path(td) / "extract"
        extract_dir.mkdir(parents=True, exist_ok=True)
        try:
            with zipfile.ZipFile(zip_in, "r") as zf:
                for m in zf.infolist():
                    target = (extract_dir / m.filename).resolve()
                    if not str(target).startswith(str(extract_dir.resolve())):
                        raise HTTPException(status_code=400, detail="Invalid zip content (path traversal).")
                zf.extractall(extract_dir)
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Invalid zip file: {e}")

        shp_files = sorted(extract_dir.rglob("*.shp"))
        valid_shp_files = [
            p
            for p in shp_files
            if "__MACOSX" not in p.parts and not p.name.startswith("._")
        ]
        if not valid_shp_files:
            raise HTTPException(status_code=400, detail="No .shp file found in uploaded zip.")
        selected_shp = valid_shp_files[0]

        try:
            gdf = gpd.read_file(selected_shp)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Could not read uploaded shapefile: {e}")
        if gdf.empty:
            raise HTTPException(status_code=400, detail="Uploaded shapefile has no features.")
        if "value" not in gdf.columns and "class" not in gdf.columns:
            raise HTTPException(status_code=400, detail="Uploaded shapefile must include 'value' or 'class' field.")

        base_dir = Path(os.environ.get("BALI_BASE_DIR", "/app/data"))
        target_dir = base_dir / "training" / "uploaded_samples" / datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        target_dir.mkdir(parents=True, exist_ok=True)
        stem = selected_shp.stem
        copied: List[Path] = []
        for fp in sorted(selected_shp.parent.glob(f"{stem}.*")):
            dst = target_dir / fp.name
            shutil.copy2(fp, dst)
            copied.append(dst)
        target_shp = target_dir / selected_shp.name

    if SessionLocal is None:
        raise HTTPException(status_code=500, detail="Database not configured; cannot persist BALI_TRAIN_SAMPLES_SHP.")

    db = SessionLocal()
    try:
        key = "BALI_TRAIN_SAMPLES_SHP"
        row = db.query(ConfigVar).filter(ConfigVar.key == key).first()
        if row is None:
            row = ConfigVar(key=key, value=str(target_shp))
            db.add(row)
        else:
            row.value = str(target_shp)
        db.commit()
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to save config var: {e}")
    finally:
        db.close()

    os.environ["BALI_TRAIN_SAMPLES_SHP"] = str(target_shp)
    try:
        from app.services import config_store

        config_store.refresh()
    except Exception:
        pass

    label_counts = _safe_label_counts(gdf)
    return {
        "success": True,
        "message": "Training samples uploaded successfully.",
        "shp_path": str(target_shp),
        "feature_count": int(len(gdf)),
        "label_counts": label_counts,
        "copied_files": [str(p) for p in copied],
    }


@app.get("/api/districts")
async def get_districts(
    shp_path: Optional[str] = None,
    field_name: str = "district",
    districts: Optional[str] = None,
    include_bbox: bool = False,
    db: Session = Depends(get_db)
):
    """
    Fetch unique district names from district.shp shapefile.
    Optionally compute a bbox for one or more districts.
    
    Args:
        shp_path: Optional path to district.shp (defaults to data/boundaries/administrative/district.shp)
        field_name: Attribute field name to extract (default: "district")
    
    Returns:
        - districts: List[str]
        - count: int
        - bbox: [[minx,miny],[maxx,maxy]] (only when requested)
    """
    gdf = _read_districts_gdf(shp_path)
    if getattr(gdf, "empty", True):
        return {"districts": [], "count": 0}

    field = _pick_district_field(gdf, field_name)

    # Get unique district names, sorted, excluding null/empty values
    vals = gdf[field].dropna().astype(str).str.strip()
    vals = vals[vals != ""].unique().tolist()
    vals.sort()

    # Compute bbox when asked, or when a district filter was supplied.
    want_bbox = bool(include_bbox) or (districts is not None and str(districts).strip() != "")
    resp: Dict[str, Any] = {"districts": vals, "count": int(len(vals))}
    if want_bbox:
        # If caller provided a filter list, bbox is for those names; otherwise bbox is for all.
        bbox_target = districts if (districts is not None and str(districts).strip() != "") else vals
        bbox = compute_districts_bbox(districts=bbox_target, shp_path=shp_path, field_name=field_name)
        resp["bbox"] = bbox or []
        resp["bbox_target_count"] = len(_parse_name_list(bbox_target))
    return resp


@app.get("/api/districts/geojson")
def get_district_geojson(
    district: str,
    shp_path: Optional[str] = None,
    field_name: str = "district",
):
    """Return district boundary as GeoJSON FeatureCollection (EPSG:4326)."""
    if not str(district or "").strip():
        raise HTTPException(status_code=400, detail="district query parameter is required")

    gdf = _read_districts_gdf(shp_path)
    if getattr(gdf, "empty", True):
        return {"type": "FeatureCollection", "features": []}

    field = _pick_district_field(gdf, field_name)
    wanted = _norm_name(district)
    series = gdf[field].dropna().astype(str)
    sub = gdf.loc[series.map(lambda v: _norm_name(v) == wanted)]
    if getattr(sub, "empty", True):
        raise HTTPException(status_code=404, detail=f"District not found: {district}")

    try:
        sub = sub.to_crs(epsg=4326)
    except Exception:
        pass

    return json.loads(sub.to_json())


class ValidationSampleRequest(BaseModel):
    aoiId: str
    year: int = Field(default=2026)
    sampleSize: int = Field(default=100, ge=100, le=50000)
    samplingMode: str = Field(default="stratified")
    layer: str = Field(default="phenology_timeseries")
    collection: Optional[str] = None


class ValidationAccuracyRequest(BaseModel):
    sampleSize: int = Field(default=5000, ge=100, le=100000)
    stratifyBy: str = Field(default="phenology_class")
    sampleId: Optional[str] = None
    aoiId: Optional[str] = None
    year: Optional[int] = None


def _parse_data_years_from_config(db: Session) -> List[int]:
    years: List[int] = []
    try:
        row = db.query(ConfigVar).filter(ConfigVar.key == "DATA_YEAR").first()
        raw = row.value if row and row.value else os.environ.get("DATA_YEAR", "")
        for part in str(raw or "").split(","):
            part = part.strip()
            if part.isdigit():
                years.append(int(part))
    except Exception:
        pass
    if not years:
        years = [datetime.utcnow().year]
    return years


@app.get("/api/phenology/thresholds")
def get_phenology_thresholds():
    thresholds, applied_at = _load_applied_phenology_thresholds()
    return {
        "thresholds": thresholds,
        "applied_at": applied_at,
        "defaults": PHENOLOGY_THRESHOLD_DEFAULTS,
    }


@app.put("/api/phenology/thresholds")
def put_phenology_thresholds(body: PhenologyThresholdsPayload):
    merged = _merge_phenology_thresholds(body.thresholds)
    if SessionLocal is None:
        raise HTTPException(status_code=500, detail="Database not configured; cannot persist phenology thresholds.")

    applied_at = datetime.utcnow().isoformat() + "Z"
    payload = json.dumps({"thresholds": merged, "applied_at": applied_at})
    db = SessionLocal()
    try:
        row = db.query(ConfigVar).filter(ConfigVar.key == PHENOLOGY_THRESHOLDS_CONFIG_KEY).first()
        if row is None:
            db.add(ConfigVar(key=PHENOLOGY_THRESHOLDS_CONFIG_KEY, value=payload))
        else:
            row.value = payload
        db.commit()
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to save phenology thresholds: {e}")
    finally:
        db.close()

    return {
        "success": True,
        "message": "Phenology thresholds applied.",
        "thresholds": merged,
        "applied_at": applied_at,
    }


@app.get("/api/validation/projects")
def get_validation_projects(db: Session = Depends(get_db)):
    from app.services import phenology_validation as pv

    gdf = _read_districts_gdf(None)
    field = _pick_district_field(gdf, "district")
    districts = (
        sorted({str(v).strip() for v in gdf[field].dropna().astype(str).tolist() if str(v).strip()})
        if not getattr(gdf, "empty", True)
        else []
    )
    years = _parse_data_years_from_config(db)
    return {"projects": pv.list_validation_projects(db, districts, years)}


@app.post("/api/validation/sample")
def create_validation_sample_endpoint(payload: ValidationSampleRequest):
    from app.services import phenology_validation as pv

    try:
        return pv.generate_validation_sample(
            aoi=payload.aoiId,
            year=int(payload.year),
            sample_size=int(payload.sampleSize),
            sampling_mode=payload.samplingMode,
            layer=payload.layer,
            collection=payload.collection,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to generate sample: {exc}") from exc


@app.get("/api/validation/sample/{sample_id}")
def get_validation_sample_endpoint(sample_id: str):
    from app.services import phenology_validation as pv

    try:
        return pv.get_validation_sample(sample_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/validation/profile/{point_id}")
def get_validation_profile_endpoint(point_id: str, sample_id: Optional[str] = None):
    from app.services import phenology_validation as pv

    if not sample_id:
        raise HTTPException(status_code=400, detail="sample_id query parameter is required")
    point = pv.get_validation_profile(sample_id, point_id)
    if not point:
        raise HTTPException(status_code=404, detail=f"Profile not found for point: {point_id}")
    return point


@app.post("/api/validation/accuracy")
def run_validation_accuracy_endpoint(
    payload: ValidationAccuracyRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    from app.services import phenology_validation as pv

    aoi = payload.aoiId
    year = payload.year
    if payload.sampleId and payload.sampleId in pv._SAMPLES:
        sample_rec = pv._SAMPLES[payload.sampleId]
        aoi = aoi or sample_rec.get("aoi")
        year = year or sample_rec.get("year")

    if not aoi:
        raise HTTPException(status_code=400, detail="aoiId is required (or provide a valid sampleId)")

    step3 = pv.find_latest_step3_pipeline(db, aoi)
    job = Job(
        job_type="phenology_validation",
        status=JobStatus.PENDING,
        config={
            "aoi": aoi,
            "year": year,
            "sample_size": payload.sampleSize,
            "stratify_by": payload.stratifyBy,
            "sample_id": payload.sampleId,
        },
        job_metadata={"step3_pipeline": step3},
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    def _run_validation_job(job_id: int) -> None:
        if SessionLocal is None:
            return
        bg_db = SessionLocal()
        try:
            row = bg_db.query(Job).filter(Job.id == job_id).first()
            if not row:
                return
            row.status = JobStatus.RUNNING
            row.started_at = datetime.utcnow()
            bg_db.commit()

            cfg = dict(row.config or {})
            started = row.started_at or datetime.utcnow()
            result = pv.run_accuracy_assessment(
                sample_id=cfg.get("sample_id"),
                aoi=str(cfg.get("aoi")),
                year=int(cfg.get("year") or datetime.utcnow().year),
                sample_size=int(cfg.get("sample_size") or 5000),
                stratify_by=str(cfg.get("stratify_by") or "phenology_class"),
            )
            elapsed = int((datetime.utcnow() - started).total_seconds())
            md = dict(row.job_metadata or {})
            md["result"] = result
            md["elapsed_seconds"] = elapsed
            row.job_metadata = md
            row.status = JobStatus.COMPLETED
            row.completed_at = datetime.utcnow()
            bg_db.commit()
        except Exception as exc:
            row = bg_db.query(Job).filter(Job.id == job_id).first()
            if row:
                row.status = JobStatus.FAILED
                row.error_message = str(exc)
                row.completed_at = datetime.utcnow()
                bg_db.commit()
        finally:
            bg_db.close()

    background_tasks.add_task(_run_validation_job, job.id)
    return {"jobId": f"job_{job.id}", "status": "pending", "step3Pipeline": step3}


@app.get("/api/validation/job/{job_id}")
def get_validation_job_endpoint(job_id: str, db: Session = Depends(get_db)):
    raw = str(job_id or "").strip()
    if raw.startswith("job_"):
        raw = raw.replace("job_", "", 1)
    try:
        numeric_id = int(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid job id") from exc

    job = db.query(Job).filter(Job.id == numeric_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Validation job not found")

    status_map = {
        JobStatus.PENDING: "pending",
        JobStatus.RUNNING: "running",
        JobStatus.COMPLETED: "completed",
        JobStatus.FAILED: "failed",
        JobStatus.CANCELLED: "failed",
    }
    md = job.job_metadata or {}
    result = md.get("result")
    elapsed = md.get("elapsed_seconds")
    if elapsed is None and job.started_at and job.completed_at:
        elapsed = int((job.completed_at - job.started_at).total_seconds())

    points_evaluated = int(result.get("sampleSize", 0)) if isinstance(result, dict) else 0
    return {
        "jobId": f"job_{job.id}",
        "status": status_map.get(job.status, "pending"),
        "elapsedSeconds": elapsed or 0,
        "pointsEvaluated": points_evaluated,
        "result": result,
        "errorMessage": job.error_message,
        "step3Pipeline": md.get("step3_pipeline"),
    }


@app.get("/api/config/schema")
def get_config_schema():
    """Get schema/description of available environment variables"""
    # Read actual .env file to get current values as defaults
    current_values: Dict[str, str] = {}

    # Prefer DB-backed values if present
    try:
        if SessionLocal is not None:
            db = SessionLocal()
            try:
                rows = db.query(ConfigVar).all()
                for r in rows:
                    current_values[r.key] = "" if r.value is None else str(r.value)
            finally:
                db.close()
    except Exception:
        pass

    # Fallback to .env if DB is empty
    if not current_values:
        env_file = _env_file_path()
        if env_file.exists():
            with open(env_file, "r") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        key, value = line.split("=", 1)
                        key = key.strip()
                        value = value.strip()
                        if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
                            value = value[1:-1]
                        current_values[key] = value
    
    # Define detailed descriptions for important variables
    detailed_schema = {
        # Database Configuration
        "DATABASE_URL": {
            "description": "PostgreSQL database connection URL\n For example: postgresql://user:password@localhost:port/database_name",
            "type": "string",
            "default": current_values.get("DATABASE_URL", "postgresql://rice_admin:rice_password@localhost:5432/rice_monitoring"),
            "required": False,
            "sensitive": True
        },
        "POSTGRES_USER": {
            "description": "PostgreSQL username",
            "type": "string",
            "default": current_values.get("POSTGRES_USER", "rice_admin"),
            "required": False
        },
        "POSTGRES_PASSWORD": {
            "description": "PostgreSQL password",
            "type": "string",
            "default": current_values.get("POSTGRES_PASSWORD", ""),
            "required": False,
            "sensitive": True
        },
        "POSTGRES_DB": {
            "description": "PostgreSQL database name",
            "type": "string",
            "default": current_values.get("POSTGRES_DB", "rice_monitoring"),
            "required": False
        },
        
        # Paths & Directories
        "WORKDIR_SENTINEL": {
            "description": "Base working directory for Sentinel toolkit",
            "type": "string",
            "default": current_values.get("WORKDIR_SENTINEL", "/app/data/intermediary/sentinel_downloads"),
            "required": False
        },
        "BALI_BASE_DIR": {
            "description": "Base directory for Bali-specific data",
            "type": "string",
            "default": current_values.get("BALI_BASE_DIR", "/app/data"),
            "required": False
        },
        "BALI_TRAIN_SAMPLES_SHP": {
            "description": "Training samples shapefile path used for rice/non-rice model training. "
                           "Can be changed from the Config Manager training samples uploader.",
            "type": "string",
            "default": current_values.get("BALI_TRAIN_SAMPLES_SHP", str(_default_training_samples_shp())),
            "required": False
        },
        "GPT_EXE": {
            "description": "ESA SNAP GPT executable path (e.g., /esa-snap/bin/gpt)",
            "type": "string",
            "default": current_values.get("GPT_EXE", "/esa-snap/bin/gpt"),
            "required": False
        },
        "CDSE_USERNAME": {
            "description": "Copernicus Data Space username for OData/password-grant fallback",
            "type": "string",
            "default": current_values.get("CDSE_USERNAME", ""),
            "required": False
        },
        "CDSE_PASSWORD": {
            "description": "Copernicus Data Space password for OData/password-grant fallback",
            "type": "string",
            "default": current_values.get("CDSE_PASSWORD", ""),
            "required": False,
            "sensitive": True
        },
        "CDSE_CLIENT_ID": {
            "description": "Copernicus Data Space OAuth client id for openEO fallback\n Read: https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Overview/Authentication.html",
            "type": "string",
            "default": current_values.get("CDSE_CLIENT_ID", ""),
            "required": False
        },
        "CDSE_CLIENT_SECRET": {
            "description": "Copernicus Data Space OAuth client secret for openEO fallback",
            "type": "string",
            "default": current_values.get("CDSE_CLIENT_SECRET", ""),
            "required": False,
            "sensitive": True
        },
        "OPENEO_MAX_RETRIES": {
            "description": "Maximum openEO retries per product (for 429/5xx transient failures)",
            "type": "integer",
            "default": current_values.get("OPENEO_MAX_RETRIES", "3"),
            "required": False
        },
        "OPENEO_RETRY_WAIT_SECONDS": {
            "description": "Retry wait (seconds) for openEO 429 rate limits",
            "type": "integer",
            "default": current_values.get("OPENEO_RETRY_WAIT_SECONDS", "5"),
            "required": False
        },
        "OPENEO_RETRY_WAIT_SECONDS_ON_5XX": {
            "description": "Retry wait (seconds) for openEO 500/504/SPARK transient failures",
            "type": "integer",
            "default": current_values.get("OPENEO_RETRY_WAIT_SECONDS_ON_5XX", "30"),
            "required": False
        },
        "OPENEO_COOLDOWN_SECONDS_ON_429": {
            "description": "Cooldown (seconds) before retrying openEO after repeated 429s",
            "type": "integer",
            "default": current_values.get("OPENEO_COOLDOWN_SECONDS_ON_429", "120"),
            "required": False
        },
        "OPENEO_COOLDOWN_SECONDS_ON_402": {
            "description": "Cooldown (seconds) before retrying openEO after 402 PaymentRequired",
            "type": "integer",
            "default": current_values.get("OPENEO_COOLDOWN_SECONDS_ON_402", "3600"),
            "required": False
        },

        # Master pipeline cron
        "MASTER_PIPELINE_CRON_ENABLED": {
            "description": "Enable scheduled (cron-like) master pipeline runs (steps 1→4)",
            "type": "boolean",
            "default": current_values.get("MASTER_PIPELINE_CRON_ENABLED", "true"),
            "required": False
        },
        "MASTER_PIPELINE_CRON_INTERVAL_DAYS": {
            "description": "Interval in days between master pipeline runs (default 30 days)",
            "type": "integer",
            "default": current_values.get("MASTER_PIPELINE_CRON_INTERVAL_DAYS", "30"),
            "required": False
        },
        "MASTER_PIPELINE_CRON_HOUR": {
            "description": "Hour of day to start the scheduled run (0-23). Default 1 (01:00).",
            "type": "integer",
            "default": current_values.get("MASTER_PIPELINE_CRON_HOUR", "1"),
            "required": False
        },
        "MASTER_PIPELINE_CRON_MINUTE": {
            "description": "Minute of hour to start the scheduled run. Default 0.",
            "type": "integer",
            "default": current_values.get("MASTER_PIPELINE_CRON_MINUTE", "0"),
            "required": False
        },
        "MASTER_PIPELINE_CRON_TIMEZONE": {
            "description": "Timezone used for scheduling HH:MM (IANA name, e.g. UTC, Asia/Jakarta). UI converts to/from browser locale automatically.",
            "type": "string",
            "default": current_values.get("MASTER_PIPELINE_CRON_TIMEZONE", "UTC"),
            "required": False
        },
        "VALID_VALUES_FREQUENCY": {
            "description": (
                "SYNC CADENCE: This parameter determines the time interval for automatic data processing. "
                "The system recommends using a 30-day interval to generate monthly composite satellite imagery."
            ),
            "type": "integer",
            "default": current_values.get("VALID_VALUES_FREQUENCY", "30"),
            "required": False,
        },
        
        # Storage & cleanup
        "AUTO_CLEANUP_INTERMEDIATE": {
            "description": (
                "When true, purge Step 1–4 intermediate satellite data "
                "(downloads, mosaics, temporal stacks, shards, local results) "
                "immediately after a successful GeoServer publish. "
                "Published WMS layers in GeoServer/PostGIS are never deleted."
            ),
            "type": "boolean",
            "default": current_values.get("AUTO_CLEANUP_INTERMEDIATE", "false"),
            "required": False,
            "display_name": "Auto-Delete Intermediate Satellite Imagery",
        },

        # GeoServer Configuration
        "GEOSERVER_URL": {
            "description": "Legacy GeoServer base URL (backward compatible). Prefer GEOSERVER_INTERNAL_URL + GEOSERVER_PUBLIC_URL. Leave blank to derive from GEOSERVER_HOST/PORT.",
            "type": "string",
            "default": current_values.get("GEOSERVER_URL", ""),
            "required": False
        },
        "GEOSERVER_HOST": {
            "description": "Docker DNS hostname of the GeoServer service (used to build INTERNAL/UPSTREAM URLs).",
            "type": "string",
            "default": current_values.get("GEOSERVER_HOST", "geoserver"),
            "required": False
        },
        "GEOSERVER_PORT": {
            "description": "GeoServer container HTTP port (internal Docker network).",
            "type": "string",
            "default": current_values.get("GEOSERVER_PORT", "8080"),
            "required": False
        },
        "GEOSERVER_INTERNAL_URL": {
            "description": "GeoServer base URL for container-to-container REST calls. Blank → http://${GEOSERVER_HOST}:${GEOSERVER_PORT}/geoserver",
            "type": "string",
            "default": current_values.get("GEOSERVER_INTERNAL_URL", ""),
            "required": False
        },
        "GEOSERVER_PUBLIC_URL": {
            "description": "GeoServer base URL for browser/UI links (via nginx). Blank → ${GEOSERVER_PUBLIC_SCHEME}://${DOMAIN_NAME}/geoserver",
            "type": "string",
            "default": current_values.get("GEOSERVER_PUBLIC_URL", ""),
            "required": False
        },
        "GEOSERVER_PROXY_BASE_URL": {
            "description": "GeoServer PROXY_BASE_URL (web.xml). Blank → auto-derived from DOMAIN_NAME + NGINX_PORT in the geoserver entrypoint.",
            "type": "string",
            "default": current_values.get("GEOSERVER_PROXY_BASE_URL", ""),
            "required": False
        },
        "GEOSERVER_UPSTREAM": {
            "description": "Nginx proxy_pass upstream for /geoserver/. Blank → http://${GEOSERVER_HOST}:${GEOSERVER_PORT}/geoserver/",
            "type": "string",
            "default": current_values.get("GEOSERVER_UPSTREAM", ""),
            "required": False
        },
        "GEOSERVER_USERNAME": {
            "description": "GeoServer admin username",
            "type": "string",
            "default": current_values.get("GEOSERVER_USERNAME", "admin"),
            "required": False
        },
        "GEOSERVER_PASSWORD": {
            "description": "GeoServer admin password",
            "type": "string",
            "default": current_values.get("GEOSERVER_PASSWORD", "geoserver"),
            "required": False,
            "sensitive": True
        },
        "GEOSERVER_WORKSPACE": {
            "description": "GeoServer workspace name",
            "type": "string",
            "default": current_values.get("GEOSERVER_WORKSPACE", "rice_monitoring"),
            "required": False
        },
        "GEOSERVER_STORE_NAME": {
            "description": "GeoServer data store name",
            "type": "string",
            "default": current_values.get("GEOSERVER_STORE_NAME", "inference_store"),
            "required": False
        },
        "DOMAIN_NAME": {
            "description": "Public domain name used by reverse proxy and external URLs",
            "type": "string",
            "default": current_values.get("DOMAIN_NAME", ""),
            "required": False
        },
        "NGINX_PORT": {
            "description": "Public listening port exposed by webserver (shown as PUBLIC_PORT in UI)",
            "type": "integer",
            "default": current_values.get("NGINX_PORT", "80"),
            "required": False,
            "display_name": "PUBLIC_PORT"
        },
        
        # API Configuration
        "API_HOST": {
            "description": "API server host",
            "type": "string",
            "default": current_values.get("API_HOST", "0.0.0.0"),
            "required": False
        },
        "API_PORT": {
            "description": "API server port",
            "type": "integer",
            "default": current_values.get("API_PORT", "8000"),
            "required": False
        },
        "API_RELOAD": {
            "description": "Enable API auto-reload (development)",
            "type": "boolean",
            "default": current_values.get("API_RELOAD", "False"),
            "required": False
        },
        
        # Redis Configuration
        "REDIS_HOST": {
            "description": "Redis host",
            "type": "string",
            "default": current_values.get("REDIS_HOST", "localhost"),
            "required": False
        },
        "REDIS_PORT": {
            "description": "Redis port",
            "type": "integer",
            "default": current_values.get("REDIS_PORT", "6379"),
            "required": False
        },
        "REDIS_DB": {
            "description": "Redis database number",
            "type": "integer",
            "default": current_values.get("REDIS_DB", "0"),
            "required": False
        },
        "REDIS_PASSWORD": {
            "description": "Redis password (if authentication is enabled)",
            "type": "string",
            "default": current_values.get("REDIS_PASSWORD", ""),
            "required": False,
            "sensitive": True
        },
        "REDIS_USERNAME": {
            "description": "Redis username (Redis 6+ ACL, optional)",
            "type": "string",
            "default": current_values.get("REDIS_USERNAME", ""),
            "required": False
        },
        "REDIS_URL": {
            "description": "Full Redis URL (overrides individual Redis settings)\n For example (default): redis://localhost:6379/0 \n With password: redis://user:password@localhost:port/0",
            "type": "string",
            "default": current_values.get("REDIS_URL", ""),
            "required": False,
            "sensitive": True
        },
        
        # Logging
        "LOG_LEVEL": {
            "description": "Logging level (DEBUG, INFO, WARNING, ERROR)",
            "type": "string",
            "default": current_values.get("LOG_LEVEL", "INFO"),
            "required": False
        }
    }
    
    # Build final schema: include all variables from .env with their current values
    final_schema = {}
    
    # First, add all variables from .env with generic descriptions if not in detailed_schema
    for key, value in current_values.items():
        if key in detailed_schema:
            # Use detailed description
            final_schema[key] = detailed_schema[key]
            # Update default with current value
            final_schema[key]["default"] = value
        else:
            # Generate generic description based on variable name
            description = key.replace("_", " ").title()
            var_type = "string"
            is_sensitive = any(sensitive_word in key.upper() for sensitive_word in ["PASSWORD", "SECRET", "KEY", "TOKEN", "URL"])
            
            # Try to infer type
            if key.endswith("_YEAR") or key.endswith("_PORT") or key.endswith("_DB") or "NUM" in key or "COUNT" in key:
                var_type = "integer"
            elif key.endswith("_THRESHOLD") or "RATIO" in key or "FRAC" in key:
                var_type = "float"
            elif key in ["API_RELOAD", "BALI_ERODE_PIXELS", "BALI_KEEP_DIRECTION", "BALI_ZERO_IS_NA"]:
                var_type = "boolean"
            
            final_schema[key] = {
                "description": description,
                "type": var_type,
                "default": value,
                "required": False,
                "sensitive": is_sensitive
            }
    
    # Also add variables from detailed_schema that might not be in .env yet
    for key, schema_info in detailed_schema.items():
        if key not in final_schema:
            final_schema[key] = schema_info
    
    return {"variables": final_schema}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",
        host=settings.API_HOST,
        port=settings.API_PORT,
        reload=settings.API_RELOAD
    )

