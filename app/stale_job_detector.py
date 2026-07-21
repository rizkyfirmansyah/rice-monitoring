"""
Detect and fail jobs that appear hung (no log activity for N minutes).

Runs periodically from the API process (APScheduler) and can be invoked manually
via /api/jobs/stale-check or summarized on /health.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.database import Job, JobStatus, LogEntry, LogLevel, PipelineExecution


@dataclass
class StaleJobAction:
    job_id: int
    job_type: str
    previous_status: str
    last_activity_at: str
    idle_minutes: float
    threshold_minutes: int
    reason: str


@dataclass
class StaleJobScanResult:
    scanned_running: int = 0
    scanned_pending: int = 0
    failed: List[StaleJobAction] = field(default_factory=list)
    skipped_grace: int = 0


_last_scan_at: Optional[datetime] = None
_last_scan_result: Optional[StaleJobScanResult] = None


def _utcnow() -> datetime:
    return datetime.utcnow()


def _no_log_threshold_minutes(job_type: str) -> int:
    jt = str(job_type or "").strip().lower()
    by_type = {
        "sentinel_download": "STALE_JOB_NO_LOG_MINUTES_SENTINEL_DOWNLOAD",
        "sentinel_process": "STALE_JOB_NO_LOG_MINUTES_SENTINEL_DOWNLOAD",
        "rs_preprocessing": "STALE_JOB_NO_LOG_MINUTES_RS_PREPROCESSING",
        "rice_training": "STALE_JOB_NO_LOG_MINUTES_RICE_TRAINING",
        "rice_inference": "STALE_JOB_NO_LOG_MINUTES_RICE_INFERENCE",
        "geoserver_publish": "STALE_JOB_NO_LOG_MINUTES_GEOSERVER_PUBLISH",
    }
    env_key = by_type.get(jt)
    if env_key:
        val = getattr(settings, env_key, None)
        if val is not None:
            return max(5, int(val))
    return max(5, int(getattr(settings, "STALE_JOB_NO_LOG_MINUTES", 45)))


def _start_grace_minutes() -> int:
    return max(0, int(getattr(settings, "STALE_JOB_START_GRACE_MINUTES", 10)))


def _pending_threshold_minutes() -> int:
    return max(0, int(getattr(settings, "STALE_JOB_PENDING_MINUTES", 0)))


def _last_log_timestamp(db: Session, job_id: int) -> Optional[datetime]:
    row = (
        db.query(func.max(LogEntry.timestamp))
        .filter(LogEntry.job_id == int(job_id))
        .scalar()
    )
    return row if isinstance(row, datetime) else None


def _job_last_activity(job: Job, last_log_at: Optional[datetime]) -> datetime:
    if last_log_at is not None:
        return last_log_at
    if job.started_at is not None:
        return job.started_at
    return job.created_at or _utcnow()


def _fail_stale_job(
    db: Session,
    job: Job,
    *,
    reason: str,
    idle_minutes: float,
    threshold_minutes: int,
    last_activity_at: datetime,
    previous_status: JobStatus,
) -> StaleJobAction:
    now = _utcnow()
    job.status = JobStatus.FAILED
    job.error_message = reason
    job.completed_at = now

    db.add(
        LogEntry(
            job_id=int(job.id),
            timestamp=now,
            level=LogLevel.ERROR,
            module="stale_job_detector",
            logger_name="stale_job_detector",
            message=reason,
            extra_data={
                "idle_minutes": round(idle_minutes, 1),
                "threshold_minutes": int(threshold_minutes),
                "last_activity_at": last_activity_at.isoformat(),
                "previous_status": previous_status.value,
            },
        )
    )

    if job.pipeline_id is not None:
        pipeline = (
            db.query(PipelineExecution)
            .filter(PipelineExecution.id == int(job.pipeline_id))
            .first()
        )
        if pipeline is not None and pipeline.status == JobStatus.RUNNING:
            pipeline.status = JobStatus.FAILED
            pipeline.error_message = (
                f"Step job {job.id} ({job.job_type}) auto-failed: no log activity for "
                f"{idle_minutes:.0f} minutes (limit {threshold_minutes}m)."
            )
            pipeline.completed_at = now

    return StaleJobAction(
        job_id=int(job.id),
        job_type=str(job.job_type),
        previous_status=previous_status.value,
        last_activity_at=last_activity_at.isoformat(),
        idle_minutes=idle_minutes,
        threshold_minutes=int(threshold_minutes),
        reason=reason,
    )


def scan_and_fail_stale_jobs(db: Session, *, dry_run: bool = False) -> StaleJobScanResult:
    """
    Mark RUNNING jobs without recent logs as FAILED.
    Optionally mark long-lived PENDING jobs as FAILED when STALE_JOB_PENDING_MINUTES > 0.
    """
    global _last_scan_at, _last_scan_result

    result = StaleJobScanResult()
    now = _utcnow()
    grace = timedelta(minutes=_start_grace_minutes())
    pending_threshold = _pending_threshold_minutes()

    running_jobs = db.query(Job).filter(Job.status == JobStatus.RUNNING).all()
    result.scanned_running = len(running_jobs)

    for job in running_jobs:
        started = job.started_at or job.created_at
        if started is not None and (now - started) < grace:
            result.skipped_grace += 1
            continue

        threshold_min = _no_log_threshold_minutes(job.job_type)
        threshold = timedelta(minutes=threshold_min)
        last_log_at = _last_log_timestamp(db, int(job.id))
        last_activity = _job_last_activity(job, last_log_at)
        idle = now - last_activity

        if idle < threshold:
            continue

        idle_minutes = idle.total_seconds() / 60.0
        reason = (
            f"Auto-failed: no log activity for {idle_minutes:.0f} minutes "
            f"(limit {threshold_min}m for {job.job_type}). "
            "The worker may be hung; restart the relevant RQ worker and retry."
        )
        prev = job.status
        action = StaleJobAction(
            job_id=int(job.id),
            job_type=str(job.job_type),
            previous_status=prev.value,
            last_activity_at=last_activity.isoformat(),
            idle_minutes=idle_minutes,
            threshold_minutes=threshold_min,
            reason=reason,
        )
        if dry_run:
            result.failed.append(action)
            continue

        result.failed.append(
            _fail_stale_job(
                db,
                job,
                reason=reason,
                idle_minutes=idle_minutes,
                threshold_minutes=threshold_min,
                last_activity_at=last_activity,
                previous_status=prev,
            )
        )

    if pending_threshold > 0:
        pending_jobs = db.query(Job).filter(Job.status == JobStatus.PENDING).all()
        result.scanned_pending = len(pending_jobs)
        pending_delta = timedelta(minutes=pending_threshold)
        for job in pending_jobs:
            created = job.created_at or now
            if (now - created) < pending_delta:
                continue
            idle_minutes = (now - created).total_seconds() / 60.0
            reason = (
                f"Auto-failed: job stayed pending for {idle_minutes:.0f} minutes "
                f"(limit {pending_threshold}m). "
                "The RQ worker queue may be blocked by a hung job — restart worker-sentinel."
            )
            prev = job.status
            action = StaleJobAction(
                job_id=int(job.id),
                job_type=str(job.job_type),
                previous_status=prev.value,
                last_activity_at=created.isoformat(),
                idle_minutes=idle_minutes,
                threshold_minutes=pending_threshold,
                reason=reason,
            )
            if dry_run:
                result.failed.append(action)
                continue
            result.failed.append(
                _fail_stale_job(
                    db,
                    job,
                    reason=reason,
                    idle_minutes=idle_minutes,
                    threshold_minutes=pending_threshold,
                    last_activity_at=created,
                    previous_status=prev,
                )
            )

    if not dry_run and result.failed:
        db.commit()

    _last_scan_at = now
    _last_scan_result = result
    return result


def get_worker_health() -> Dict[str, Any]:
    """Best-effort RQ worker / queue snapshot from Redis."""
    out: Dict[str, Any] = {
        "ok": False,
        "queues": {},
        "workers": [],
        "error": None,
    }
    try:
        from rq import Worker

        from app.redis_client import get_queue, get_redis_client

        redis_conn = get_redis_client()
        queue_names = [
            "default",
            "sentinel_download",
            "rs_preprocessing",
            "rice_training",
            "rice_inference",
        ]
        for qname in queue_names:
            try:
                q = get_queue(qname)
                out["queues"][qname] = {
                    "queued": int(q.count),
                    "started": int(q.started_job_registry.count),
                    "failed": int(q.failed_job_registry.count),
                }
            except Exception as e:
                out["queues"][qname] = {"error": str(e)}

        workers: List[Dict[str, Any]] = []
        for w in Worker.all(connection=redis_conn):
            current_job = w.get_current_job()
            workers.append(
                {
                    "name": w.name,
                    "queues": list(w.queue_names() or []),
                    "state": w.get_state(),
                    "current_job_id": getattr(current_job, "id", None) if current_job else None,
                    "birth_date": w.birth_date.isoformat() if w.birth_date else None,
                    "last_heartbeat": w.last_heartbeat.isoformat() if w.last_heartbeat else None,
                }
            )
        out["workers"] = workers
        out["ok"] = True
    except Exception as e:
        out["error"] = str(e)
    return out


def get_detector_status(db: Session) -> Dict[str, Any]:
    """Summary for /health and operator dashboards."""
    running_count = db.query(Job).filter(Job.status == JobStatus.RUNNING).count()
    pending_count = db.query(Job).filter(Job.status == JobStatus.PENDING).count()

    stale_candidates = 0
    now = _utcnow()
    grace = timedelta(minutes=_start_grace_minutes())
    for job in db.query(Job).filter(Job.status == JobStatus.RUNNING).all():
        started = job.started_at or job.created_at
        if started is not None and (now - started) < grace:
            continue
        threshold = timedelta(minutes=_no_log_threshold_minutes(job.job_type))
        last_activity = _job_last_activity(job, _last_log_timestamp(db, int(job.id)))
        if (now - last_activity) >= threshold:
            stale_candidates += 1

    return {
        "enabled": bool(getattr(settings, "STALE_JOB_DETECTOR_ENABLED", True)),
        "interval_minutes": int(getattr(settings, "STALE_JOB_DETECTOR_INTERVAL_MINUTES", 5)),
        "no_log_minutes_default": int(getattr(settings, "STALE_JOB_NO_LOG_MINUTES", 45)),
        "start_grace_minutes": _start_grace_minutes(),
        "pending_minutes": _pending_threshold_minutes(),
        "last_scan_at": _last_scan_at.isoformat() if _last_scan_at else None,
        "last_scan_failed_count": len(_last_scan_result.failed) if _last_scan_result else 0,
        "running_jobs": int(running_count),
        "pending_jobs": int(pending_count),
        "stale_candidates": int(stale_candidates),
        "workers": get_worker_health(),
    }
