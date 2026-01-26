"""FastAPI application main entry point"""
from fastapi import FastAPI, Depends, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session
from typing import List, Optional, Dict, Any, Union
from pydantic import BaseModel
from datetime import datetime
from pathlib import Path
from datetime import timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.database import Base, engine, get_db, SessionLocal, Job, PipelineExecution, LogEntry, JobStatus, ConfigVar
from app.orchestrator import PipelineOrchestrator
from app.config import settings

# Create tables on startup
Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="Rice Monitoring Microservice",
    description="A microservice for orchestrating Sentinel & Landsat data processing and rice paddy monitoring",
    version="1.0.0"
)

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


def _frontend_build_dir() -> Path:
    """
    Resolve the React build directory robustly.

    Background jobs may call os.chdir(...), so using relative paths (like "web/build")
    can intermittently fail. We anchor paths to the project root (parent of app/).
    """
    candidates = [
        _project_root_dir() / "web" / "build",  # preferred (repo root)
        Path("/app/web/build"),  # common Docker layout
        Path.cwd() / "web" / "build",  # last-resort
    ]
    for c in candidates:
        if c.exists():
            return c
    # Default to the most likely location even if it doesn't exist yet
    return candidates[0]


# Mount static files for React frontend (if built)
frontend_build = _frontend_build_dir()
if frontend_build.exists():
    app.mount("/static", StaticFiles(directory=str(frontend_build / "static")), name="static")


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

    # After loading, resolve template variables (e.g. <AOI_SLUG>, $BALI_BASE_DIR)
    try:
        from app.services.config_resolver import resolve_templates

        snapshot = {k: str(v) for k, v in os.environ.items()}
        resolved = resolve_templates(snapshot)
        os.environ.update(resolved)
    except Exception:
        pass

    # Also refresh the in-process config cache
    try:
        from app.services import config_store

        config_store.refresh()
    except Exception:
        pass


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


# Pydantic models for request/response
class JobCreate(BaseModel):
    job_type: str
    config: dict


class PipelineCreate(BaseModel):
    name: str
    steps: List[dict]
    # Sanity cleanup (delete raw/intermediate data) options
    cleanup_raw: bool = True
    cleanup_after_publish: bool = True
    cleanup_context: Optional[Dict[str, Any]] = None  # optional hints: {step1_job_id, step2_job_id, step3_job_id}
    pipeline_id: Optional[int] = None


class MasterPipelineRequest(BaseModel):
    """Optional overrides for the master pipeline run."""
    # Sentinel download
    bounds: Optional[List[List[float]]] = None
    years: Optional[List[int]] = None
    months: Optional[List[int]] = None
    collection: str = "s1"
    search_method: str = "intersect"
    overlap: float = 25.0
    sentinel_option: str = "fetch"  # fetch | metadata
    sentinel_workdir: Optional[str] = None

    # RS preprocessing
    rs_year: Optional[int] = None
    sensor: str = "sentinel30"
    frequency: int = 30
    rs_overlap: bool = False
    # Allow multi-index preprocessing (e.g. ["NDVI","LSWI"]) for Step 2 merge/count_valid
    index: Union[str, List[str]] = "NDVI"
    rs_steps: Optional[List[str]] = None

    # Rice ML
    include_training: bool = False
    aoi: Optional[List[str]] = None  # e.g. ["Tabanan", "Gianyar"] - list of district names
    inference_steps: Optional[List[dict]] = None

    # Sanity cleanup (default ON): delete raw/intermediate data after successful run
    cleanup_raw: bool = True


# -----------------------------------------------------------------------------
# Master pipeline scheduler + shared step builder
# -----------------------------------------------------------------------------

_scheduler: Optional[BackgroundScheduler] = None

def _next_run_at(hour: int, minute: int) -> datetime:
    """
    Compute the next run time at HH:MM in the current container time.
    (Most containers run in UTC unless configured otherwise.)
    """
    now = datetime.now()
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= now:
        candidate = candidate + timedelta(days=1)
    return candidate


def _build_master_steps(req: MasterPipelineRequest) -> List[dict]:
    """
    Build the full master pipeline steps list (1→4).
    Shared by HTTP endpoint and the cron scheduler so behavior is consistent.
    """
    from app.services import config_store

    # Refresh runtime config from Postgres (so UI changes apply immediately).
    # `.env` is treated as static baseline and is not reloaded at runtime.
    _load_config_vars_from_db_into_environ()
    # Ensure config cache is refreshed too (best-effort)
    try:
        config_store.refresh()
    except Exception:
        pass

    default_bounds = [[114.431628, -8.061622], [115.712436, -8.849259]]
    bounds = req.bounds or default_bounds

    # Calculate past 6 months if not explicitly provided
    if req.months is None:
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
        years = sorted(list(years_set)) if req.years is None else req.years
    else:
        months = req.months
        years = req.years or [config_store.get_int("DATA_YEAR", config_store.get_int("HLS_YEAR", 2024))]

    sentinel_workdir = req.sentinel_workdir or config_store.get_str("WORKDIR_SENTINEL", "") or str(Path(settings.BALI_BASE_DIR) / "sentinel_downloads")
    rs_year = req.rs_year or years[0]
    rs_steps = req.rs_steps or ["mosaic", "indices", "merge", "count_valid", "s1_extraction", "feature_parquet"]

    # ML defaults
    aoi = req.aoi or config_store.get_str("BALI_AOI_NAMES", "Tabanan").split(",")[0].strip() or "Tabanan"
    inference_steps = req.inference_steps or [
        # Step 1: Build ID slices (prerequisite - creates slice_XXXX.parquet files)
        {"name": "build_id_slices", "type": "build_id_slices", "config": {"aoi": aoi, "num_slices": 90}},
        # Step 2: Timeseries processing (processes each slice)
        {"name": "timeseries", "type": "timeseries", "config": {"index": 0, "aoi": aoi}},
        # Step 3: Inference (runs ML model on each timeseries slice)
        {"name": "inference", "type": "inference", "config": {"index": 0, "aoi": aoi}},
        # Step 4: Merge all inference shards into final GeoTIFFs
        {"name": "merge", "type": "merge", "config": {"args": []}},
    ]

    steps: List[dict] = [
        {
            "name": "sentinel_download",
            "type": "sentinel_download",
            "config": {
                "WORKDIR": sentinel_workdir,
                "BOUNDS": bounds,
                "YEARS": years,
                "MONTHS": months,
                "COLLECTION": req.collection,
                "SEARCH_METHOD": req.search_method,
                "OVERLAP": req.overlap,
                "workdir": sentinel_workdir,
                "bounds": bounds,
                "years": years,
                "months": months,
                "collection": req.collection,
                "search_method": req.search_method,
                "overlap": req.overlap,
                "option": req.sentinel_option,
            },
        },
        {
            "name": "rs_preprocessing",
            "type": "rs_preprocessing",
            "config": {
                "workdir": str(Path(settings.BALI_BASE_DIR)),
                "year": rs_year,
                "sensor": req.sensor,
                "frequency": req.frequency,
                "overlap": req.rs_overlap,
                "index": req.index,
                "steps": rs_steps,
                "outdir": "mosaic_imageries",
                "aoi": req.aoi or [aoi] if aoi else None,
                "collection": req.collection,
                "env": {"workdir": str(Path(settings.BALI_BASE_DIR))},
            },
        },
    ]

    if req.include_training:
        steps.append({"name": "rice_training", "type": "rice_training", "config": {"aoi": aoi, "env": {}}})

    steps.append({"name": "rice_inference", "type": "rice_inference", "config": {"steps": inference_steps, "env": {}}})

    # Step 4: publish inference results to GeoServer
    steps.append(
        {
            "name": "geoserver_publish",
            "type": "geoserver_publish",
            "config": {
                "input_dir": "results/inference",
                "output_format": "vector",
                "output_dir": "results/inference/vectors",
                "class_value": 1,
                "pattern": "*_class_xgb.tif",
            },
        }
    )

    return steps


def _cron_run_master_pipeline():
    """Cron-triggered master pipeline run (creates DB row + runs full pipeline)."""
    if SessionLocal is None:
        return
    db = SessionLocal()
    try:
        req = MasterPipelineRequest()  # defaults
        steps = _build_master_steps(req)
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
        orch.execute_full_pipeline_existing(pipeline_obj.id, {"name": "master_pipeline_cron", "steps": steps})
    finally:
        db.close()


@app.on_event("startup")
def _start_master_cron():
    global _scheduler
    if not settings.MASTER_PIPELINE_CRON_ENABLED:
        return
    if _scheduler is not None:
        return
    if SessionLocal is None:
        return

    start_date = _next_run_at(settings.MASTER_PIPELINE_CRON_HOUR, settings.MASTER_PIPELINE_CRON_MINUTE)
    _scheduler = BackgroundScheduler(timezone=settings.MASTER_PIPELINE_CRON_TIMEZONE)
    _scheduler.add_job(
        _cron_run_master_pipeline,
        trigger=IntervalTrigger(days=settings.MASTER_PIPELINE_CRON_INTERVAL_DAYS, start_date=start_date),
        id="master_pipeline_cron",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=3600,
    )
    _scheduler.start()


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
    """Ensure scheduler exists and master job is registered."""
    global _scheduler
    if not settings.MASTER_PIPELINE_CRON_ENABLED:
        raise HTTPException(status_code=400, detail="Master pipeline scheduler is disabled")
    if SessionLocal is None:
        raise HTTPException(status_code=500, detail="Database is not configured")
    if _scheduler is None:
        _scheduler = BackgroundScheduler(timezone=settings.MASTER_PIPELINE_CRON_TIMEZONE)
        _scheduler.start()

    job = _scheduler.get_job("master_pipeline_cron")
    if job is None:
        start_date = _next_run_at(settings.MASTER_PIPELINE_CRON_HOUR, settings.MASTER_PIPELINE_CRON_MINUTE)
        _scheduler.add_job(
            _cron_run_master_pipeline,
            trigger=IntervalTrigger(days=settings.MASTER_PIPELINE_CRON_INTERVAL_DAYS, start_date=start_date),
            id="master_pipeline_cron",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )


@app.get("/api/pipelines/master/schedule")
def get_master_pipeline_schedule():
    """
    Get the current master pipeline schedule (API-side APScheduler).
    """
    global _scheduler
    scheduled_time = f"{int(settings.MASTER_PIPELINE_CRON_HOUR):02d}:{int(settings.MASTER_PIPELINE_CRON_MINUTE):02d}"
    interval_days = int(settings.MASTER_PIPELINE_CRON_INTERVAL_DAYS)
    tz = settings.MASTER_PIPELINE_CRON_TIMEZONE

    next_run_time = None
    if _scheduler is not None:
        job = _scheduler.get_job("master_pipeline_cron")
        if job is not None and getattr(job, "next_run_time", None) is not None:
            next_run_time = job.next_run_time.isoformat()

    return {
        "enabled": bool(settings.MASTER_PIPELINE_CRON_ENABLED),
        "scheduled_time": scheduled_time,
        "interval_days": interval_days,
        "timezone": tz,
        "next_run_time": next_run_time,
    }


@app.post("/api/pipelines/master/schedule")
def set_master_pipeline_schedule(req: MasterPipelineScheduleRequest):
    """
    Update the master pipeline schedule at runtime.
    This does NOT require service restart and will take effect immediately.
    """
    global _scheduler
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
    assert _scheduler is not None
    _scheduler.add_job(
        _cron_run_master_pipeline,
        trigger=IntervalTrigger(days=int(req.interval_days), start_date=start_date),
        id="master_pipeline_cron",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=3600,
    )

    job = _scheduler.get_job("master_pipeline_cron")
    next_run_time = None
    if job is not None and getattr(job, "next_run_time", None) is not None:
        next_run_time = job.next_run_time.isoformat()

    return {
        "enabled": True,
        "scheduled_time": f"{hour:02d}:{minute:02d}",
        "interval_days": int(req.interval_days),
        "timezone": settings.MASTER_PIPELINE_CRON_TIMEZONE,
        "next_run_time": next_run_time,
        "message": f"Scheduled master pipeline at {hour:02d}:{minute:02d} every {int(req.interval_days)} days",
    }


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
    """Root endpoint - serve web UI if available, otherwise return API info"""
    frontend_build = _frontend_build_dir()
    index_file = frontend_build / "index.html"
    if index_file.exists():
        with open(index_file, "r") as f:
            return f.read()
    # Fallback if frontend not built
    return """
    <!DOCTYPE html>
    <html>
    <head><title>Rice Monitoring Microservice API</title></head>
    <body>
        <h1>Rice Monitoring Microservice API</h1>
        <p>Version: 1.0.0</p>
        <ul>
            <li><a href="/docs">API Documentation (Swagger)</a></li>
            <li><a href="/redoc">API Documentation (ReDoc)</a></li>
            <li><a href="/api/config">Configuration API</a></li>
            <li><a href="/config">Configuration UI</a></li>
        </ul>
        <p><em>To enable the configuration UI, run 'npm run build' in the web directory.</em></p>
    </body>
    </html>
    """


@app.get("/config", response_class=HTMLResponse)
def config_page():
    """Serve React web UI at /config route"""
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
        <p>Web UI not built. Please run 'npm run build' in the web directory.</p>
        <p><a href="/api/config">View Configuration API</a></p>
    </body>
    </html>
    """


@app.get("/health")
def health_check():
    """Health check endpoint"""
    return {"status": "healthy", "timestamp": datetime.utcnow().isoformat()}


@app.get("/api/sentinel/self-check")
def sentinel_self_check():
    """
    Tiny Step-1 readiness check (no network calls).
    Verifies local dependencies and basic filesystem/credential presence.
    """
    from app.services.hls_download import self_check_step1

    return self_check_step1()


@app.post("/api/jobs", response_model=JobResponse, status_code=201)
def create_job(
    job: JobCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """Create and execute a new job"""
    orchestrator = PipelineOrchestrator(db)
    job_obj = orchestrator.create_job(job.job_type, job.config)
    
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
            elif job_type == "sentinel_process":
                orch.execute_sentinel_process(job_row, config)
            elif job_type == "rs_preprocessing":
                orch.execute_rs_preprocessing(job_row, config)
            elif job_type == "rice_training":
                orch.execute_rice_training(job_row, config)
            elif job_type == "rice_inference":
                orch.execute_rice_inference(job_row, config)
            else:
                job_row.status = JobStatus.FAILED
                job_row.error_message = f"Unknown job type: {job_type}"
                job_row.completed_at = datetime.utcnow()
                bg_db.commit()
        finally:
            bg_db.close()

    # Execute in background based on job type
    if job.job_type not in ["sentinel_download", "sentinel_process", "rs_preprocessing", "rice_training", "rice_inference"]:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown job type: {job.job_type}. Supported types: sentinel_download, sentinel_process, rs_preprocessing, rice_training, rice_inference"
        )

    background_tasks.add_task(run_job_background, job_obj.id, job.job_type, job.config)
    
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
    pipeline_obj = None
    if pipeline.pipeline_id is not None:
        pipeline_obj = db.query(PipelineExecution).filter(PipelineExecution.id == int(pipeline.pipeline_id)).first()
        if not pipeline_obj:
            raise HTTPException(status_code=404, detail="Pipeline not found")
        existing_steps = list(pipeline_obj.steps or [])
        pipeline_obj.steps = [*existing_steps, *(pipeline.steps or [])]
        pipeline_obj.status = JobStatus.PENDING
        pipeline_obj.error_message = None
        db.commit()
        db.refresh(pipeline_obj)
    else:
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
    - RS preprocessing (rs_mapper_lib)
    - Rice ML (rice-mapper) training(optional) + inference
    """
    steps = _build_master_steps(req)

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
        bg_db = SessionLocal()
        try:
            orch = PipelineOrchestrator(bg_db)
            orch.execute_full_pipeline_existing(pipeline_id, pipeline_config)
        finally:
            bg_db.close()

    background_tasks.add_task(
        run_pipeline_background,
        pipeline_obj.id,
        {"name": "master_pipeline", "steps": steps, "cleanup_raw": bool(req.cleanup_raw), "cleanup_after_publish": True},
    )

    return pipeline_obj


@app.post("/api/pipelines/{pipeline_id}/cancel", status_code=200)
def cancel_pipeline(pipeline_id: int, db: Session = Depends(get_db)):
    pipeline = db.query(PipelineExecution).filter(PipelineExecution.id == pipeline_id).first()
    if not pipeline:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    if pipeline.status in [JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED]:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot cancel pipeline with status: {pipeline.status.value}"
        )

    pipeline.status = JobStatus.CANCELLED
    pipeline.error_message = pipeline.error_message or "Canceled via UI"
    pipeline.completed_at = datetime.utcnow()
    db.commit()

    return {"message": f"Pipeline {pipeline_id} cancelled", "status": JobStatus.CANCELLED.value}


@app.get("/api/results/inference")
def list_inference_outputs(max_items: int = 500):
    """List inference outputs (typically under $BALI_BASE_DIR/results/inference)."""
    from app.services import config_store

    base_dir = config_store.get_str("BALI_BASE_DIR", str(settings.BALI_BASE_DIR))
    inference_dir = Path(base_dir) / "results" / "inference"

    if not inference_dir.exists():
        return {"base_dir": str(inference_dir), "exists": False, "items": []}

    items = []
    for p in sorted(inference_dir.iterdir()):
        if p.name.startswith("."):
            continue
        try:
            st = p.stat()
            items.append(
                {
                    "path": str(p.relative_to(inference_dir)),
                    "is_dir": p.is_dir(),
                    "size_bytes": None if p.is_dir() else st.st_size,
                    "modified_at": datetime.fromtimestamp(st.st_mtime).isoformat(),
                }
            )
            if len(items) >= max_items:
                break
        except Exception:
            continue

    return {"base_dir": str(inference_dir), "exists": True, "items": items}


@app.delete("/api/results/inference", status_code=200)
def delete_inference_outputs():
    """Delete all files and directories under results/inference"""
    import shutil
    from app.services import config_store

    base_dir = config_store.get_str("BALI_BASE_DIR", str(settings.BALI_BASE_DIR))
    inference_dir = Path(base_dir) / "results" / "inference"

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


def _resolve_sentinel_downloads_base_dir() -> Path:
    """
    Resolve the sentinel downloads base directory.

    """
    from app.services import config_store

    base_dir = config_store.get_str("BALI_BASE_DIR", str(settings.BALI_BASE_DIR))
    workdir_sentinel = config_store.get_str("WORKDIR_SENTINEL", "") or str(settings.SENTINEL_DOWNLOADS_DIR)
    p = Path(workdir_sentinel)
    if not p.is_absolute():
        p = Path(base_dir) / p
    return p


def _safe_sentinel_rel_path(path: Optional[str]) -> str:
    raw = "" if path is None else str(path)
    raw = raw.strip().lstrip("/")
    if raw in ("", "."):
        return ""
    if "\x00" in raw:
        raise HTTPException(status_code=400, detail="Invalid path")
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise HTTPException(status_code=400, detail="Invalid path")
    return "/".join(parts)


def _safe_join_under_base(base_dir: Path, rel_path: str) -> Path:
    base_resolved = base_dir.resolve()
    target = (base_resolved / rel_path).resolve()
    if target == base_resolved:
        return target
    if not str(target).startswith(str(base_resolved) + "/"):
        raise HTTPException(status_code=400, detail="Invalid path")
    return target


@app.get("/api/sentinel_downloads")
def list_sentinel_downloads(path: Optional[str] = None):
    """List folders/files under the sentinel downloads base directory (non-recursive)."""
    rel = _safe_sentinel_rel_path(path)
    base_dir = _resolve_sentinel_downloads_base_dir()
    target_dir = _safe_join_under_base(base_dir, rel)

    if not base_dir.exists():
        return {"base_dir": str(base_dir), "exists": False, "path": rel, "items": []}
    if not target_dir.exists():
        raise HTTPException(status_code=404, detail=f"Path not found: {rel or '.'}")
    if not target_dir.is_dir():
        raise HTTPException(status_code=400, detail=f"Not a directory: {rel}")

    items = []
    try:
        children = list(target_dir.iterdir())
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to list directory: {str(e)}")

    def _sort_key(p: Path):
        return (0 if p.is_dir() else 1, p.name.lower())

    for p in sorted(children, key=_sort_key):
        if p.name.startswith("."):
            continue
        try:
            st = p.stat()
            items.append(
                {
                    "name": p.name,
                    "path": str(p.relative_to(base_dir).as_posix()),
                    "is_dir": p.is_dir(),
                    "size_bytes": None if p.is_dir() else st.st_size,
                    "modified_at": datetime.fromtimestamp(st.st_mtime).isoformat(),
                }
            )
        except Exception:
            continue

    return {"base_dir": str(base_dir), "exists": True, "path": rel, "items": items}


@app.delete("/api/sentinel_downloads", status_code=200)
def delete_sentinel_download_item(path: str):
    """Delete a file or folder under the sentinel downloads base directory."""
    import shutil

    rel = _safe_sentinel_rel_path(path)
    if not rel:
        raise HTTPException(status_code=400, detail="Refusing to delete sentinel downloads root. Provide a non-empty path.")

    base_dir = _resolve_sentinel_downloads_base_dir()
    target = _safe_join_under_base(base_dir, rel)

    if not target.exists():
        raise HTTPException(status_code=404, detail=f"Path not found: {rel}")

    try:
        if target.is_dir():
            shutil.rmtree(target)
            return {"deleted": True, "path": rel, "is_dir": True, "message": f"Deleted folder: {rel}"}
        target.unlink()
        return {"deleted": True, "path": rel, "is_dir": False, "message": f"Deleted file: {rel}"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to delete {rel}: {str(e)}")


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
                'REDIS', 'API', 'RQ', 'LOG', 'SENTINEL', 'RICE', 'SUB_PROVINCE',
                'PROVINCE', 'SENSOR', 'FREQUENCY', 'INDEX', 'MERGER', 'COG',
                'SBATCH', 'PYTHON', 'BASE_ENV', 'REGENCIES', 'INFERENCE', 'GEOSERVER'
            ]):
                env_vars[key] = os.environ[key]
    
    # Return a resolved view so template values reflect current AOI_SLUG etc.
    try:
        from app.services.config_resolver import resolve_templates

        env_vars = resolve_templates(env_vars)
    except Exception:
        pass
    
    return {"variables": env_vars}


@app.post("/api/config", response_model=EnvVarsResponse)
def update_config(updates: dict):
    """Update environment variables (writes to Postgres config_vars; refreshes in-process caches)."""

    if SessionLocal is None:
        raise HTTPException(status_code=500, detail="Database not configured; cannot persist config vars.")

    # Persist to DB
    db = SessionLocal()
    try:
        for key, value in (updates or {}).items():
            if not key:
                    continue
            key = str(key).strip()
            if not key:
                continue
            val_str = "" if value is None else str(value)
            row = db.query(ConfigVar).filter(ConfigVar.key == key).first()
            if row is None:
                row = ConfigVar(key=key, value=val_str)
                db.add(row)
            else:
                row.value = val_str
        db.commit()

        # Refresh in-process environment from DB (single source of truth: config_vars).
        # This keeps any remaining env-readers/subprocesses consistent without manually patching keys.
        try:
            _load_config_vars_from_db_into_environ()
        except Exception:
            pass

        # Return the full set
        rows = db.query(ConfigVar).all()
        merged = {r.key: ("" if r.value is None else str(r.value)) for r in rows}
        # Refresh in-process config cache (resolved view)
        try:
            from app.services import config_store

            config_store.refresh()
        except Exception:
            pass
        return {"variables": merged, "success": True, "message": "Configuration updated successfully (stored in Postgres)"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to update configuration: {str(e)}")
    finally:
        db.close()

@app.get("/api/districts")
async def get_districts(
    field_name: str = "district",
    db: Session = Depends(get_db)
):
    """
    Fetch unique district names from the PostGIS `public.district` table.
    
    Args:
        field_name: Column name to extract (default: "district")
    
    Returns:
        List of unique district names
    """
    try:
        from sqlalchemy import inspect, text

        if '"' in field_name:
            raise HTTPException(status_code=400, detail="Invalid field_name")

        bind = db.get_bind()
        inspector = inspect(bind)

        if not inspector.has_table("district", schema="public"):
            raise HTTPException(status_code=404, detail="Table not found: public.district")

        available_fields = [c["name"] for c in inspector.get_columns("district", schema="public")]
        if field_name not in set(available_fields):
            raise HTTPException(
                status_code=400,
                detail=f"Field '{field_name}' not found in database table public.district. Available fields: {', '.join(available_fields)}",
            )

        q = text(
            f"""
            SELECT DISTINCT BTRIM(CAST("{field_name}" AS TEXT)) AS name
            FROM public.district
            WHERE "{field_name}" IS NOT NULL
              AND BTRIM(CAST("{field_name}" AS TEXT)) <> ''
            ORDER BY name
            """
        )
        districts = db.execute(q).scalars().all()
        return {"districts": districts, "count": len(districts)}
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Error querying database: {str(e)}"
        )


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
    # Resolve template values so schema defaults show concrete paths for the current AOI_SLUG.
    try:
        from app.services.config_resolver import resolve_templates

        current_values = resolve_templates(current_values)
    except Exception:
        pass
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
            "description": "PostgreSQL database connection URL",
            "type": "string",
            "default": current_values.get("DATABASE_URL", "postgresql://rice_admin:rice_password@postgres:5432/rice_monitoring"),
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
            "default": current_values.get("WORKDIR_SENTINEL", "/app/data"),
            "required": False
        },
        "BALI_BASE_DIR": {
            "description": "Base directory for Bali-specific data",
            "type": "string",
            "default": current_values.get("BALI_BASE_DIR", "/app/data"),
            "required": False
        },
        "GEOSERVER_DATA_ROOT": {
            "description": "GeoServer-visible data root for file-based stores (e.g., /var/local/geoserver/data)",
            "type": "string",
            "default": current_values.get("GEOSERVER_DATA_ROOT", "/var/local/geoserver/data"),
            "required": False
        },
        "GPT_EXE": {
            "description": "ESA SNAP GPT executable path (e.g., /esa-snap/bin/gpt)",
            "type": "string",
            "default": current_values.get("GPT_EXE", "/esa-snap/bin/gpt"),
            "required": False
        },
        "XGB_MODEL_PATH": {
            "description": "XGBoost rice model path used by Step 3 inference",
            "type": "string",
            "default": current_values.get("XGB_MODEL_PATH", "/app/data/results/model/xgb_rice_model.joblib"),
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
            "description": "Timezone used for scheduling (container default is usually UTC).",
            "type": "string",
            "default": current_values.get("MASTER_PIPELINE_CRON_TIMEZONE", "UTC"),
            "required": False
        },
        
        # GeoServer Configuration
        "GEOSERVER_URL": {
            "description": "Legacy GeoServer base URL (backward compatible). Prefer GEOSERVER_INTERNAL_URL + GEOSERVER_PUBLIC_URL.",
            "type": "string",
            "default": current_values.get("GEOSERVER_URL", "http://geoserver:8080/geoserver"),
            "required": False
        },
        "GEOSERVER_INTERNAL_URL": {
            "description": "GeoServer base URL for container-to-container REST calls (e.g., http://geoserver:8080/geoserver)",
            "type": "string",
            "default": current_values.get("GEOSERVER_INTERNAL_URL", current_values.get("GEOSERVER_URL", "http://geoserver:8080/geoserver")),
            "required": False
        },
        "GEOSERVER_PUBLIC_URL": {
            "description": "GeoServer base URL for browser/UI links (e.g., http://localhost:8080/geoserver)",
            "type": "string",
            "default": current_values.get("GEOSERVER_PUBLIC_URL", "http://localhost:8080/geoserver"),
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
            "description": "Full Redis URL (overrides individual Redis settings)",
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
