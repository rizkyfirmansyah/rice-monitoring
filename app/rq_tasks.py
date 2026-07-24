from __future__ import annotations

from datetime import datetime
from typing import Any, Dict

from app.database import SessionLocal, Job, JobStatus, LogEntry, LogLevel
from app.orchestrator import PipelineOrchestrator


def mark_db_job_failed_from_rq(
    job,
    connection,
    typ,
    value,
    traceback,
) -> None:
    """
    RQ on_failure callback.

    Covers cases where the work-horse is SIGKILL'd (OOM) and the job body
    never runs its except handler — without this, Postgres stays RUNNING until
    the stale-job detector fires.
    """
    del connection, traceback  # unused; kept for RQ callback signature
    if SessionLocal is None:
        return
    try:
        args = list(getattr(job, "args", ()) or ())
        db_job_id = int(args[0]) if args else None
    except Exception:
        db_job_id = None
    if not db_job_id:
        return

    exc_name = getattr(typ, "__name__", None) or (
        type(value).__name__ if value is not None else "WorkerFailure"
    )
    exc_msg = str(value) if value is not None else "RQ work-horse terminated unexpectedly"
    # Signal 9 / OOM is the common rice_inference failure mode.
    reason = f"RQ worker failed ({exc_name}): {exc_msg}"
    if "signal 9" in exc_msg.lower() or "sigkill" in exc_msg.lower() or "terminated unexpectedly" in exc_msg.lower():
        reason = (
            "RQ work-horse killed (often OOM / signal 9) during job execution. "
            f"Details: {exc_msg}"
        )

    db = SessionLocal()
    try:
        job_row = db.query(Job).filter(Job.id == int(db_job_id)).first()
        if not job_row:
            return
        if job_row.status in (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED):
            return
        now = datetime.utcnow()
        job_row.status = JobStatus.FAILED
        job_row.error_message = reason[:2000]
        job_row.completed_at = now
        db.add(
            LogEntry(
                job_id=int(job_row.id),
                timestamp=now,
                level=LogLevel.ERROR,
                module="rq_worker",
                logger_name="rq_worker",
                message=reason[:2000],
                extra_data={"rq_job_id": str(getattr(job, "id", "") or "")},
            )
        )
        db.commit()
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
    finally:
        db.close()


def run_job_task(job_id: int, job_type: str, config: Dict[str, Any]) -> None:
    """
    Execute a single step job from RQ worker context.
    """
    if SessionLocal is None:
        return
    db = SessionLocal()
    try:
        # Load DB-backed config into os.environ before job execution (worker has no FastAPI startup).
        try:
            from app.services import config_store

            resolved = config_store.refresh(db_session=db)
            if resolved:
                import os

                os.environ.update({k: str(v) for k, v in resolved.items()})
        except Exception:
            pass

        orch = PipelineOrchestrator(db)
        job_row = db.query(Job).filter(Job.id == int(job_id)).first()
        if not job_row:
            return
        if job_row.status == JobStatus.CANCELLED:
            return

        # Mark RUNNING as soon as the worker picks up the job so the UI does not
        # show "pending" while a long download is already in progress.
        if job_row.status == JobStatus.PENDING:
            job_row.status = JobStatus.RUNNING
            if not job_row.started_at:
                job_row.started_at = datetime.utcnow()
            db.commit()

        step = str(job_type or "").strip()
        try:
            if step == "sentinel_download":
                orch.execute_sentinel_download(job_row, config or {})
            elif step == "sentinel_process":
                orch.execute_sentinel_process(job_row, config or {})
            elif step == "rs_preprocessing":
                orch.execute_rs_preprocessing(job_row, config or {})
            elif step == "rice_training":
                orch.execute_rice_training(job_row, config or {})
            elif step == "rice_inference":
                orch.execute_rice_inference(job_row, config or {})
            elif step == "geoserver_publish":
                orch.execute_geoserver_publish(job_row, config or {})
            else:
                job_row.status = JobStatus.FAILED
                job_row.error_message = f"Unknown job type: {step}"
                job_row.completed_at = datetime.utcnow()
                db.commit()
        except Exception as e:
            db.refresh(job_row)
            if job_row.status not in (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED):
                job_row.status = JobStatus.FAILED
                job_row.error_message = str(e)
                job_row.completed_at = datetime.utcnow()
                db.commit()
            raise
    finally:
        db.close()


def enqueue_kwargs() -> Dict[str, Any]:
    """Shared RQ enqueue options including OOM/SIGKILL failure reporting."""
    try:
        from rq import Callback

        # String path so workers can import the callback without pickling a local ref.
        on_failure: Any = Callback("app.rq_tasks.mark_db_job_failed_from_rq")
    except Exception:
        on_failure = mark_db_job_failed_from_rq
    return {
        "job_timeout": -1,  # allow long geospatial/ML steps
        "result_ttl": 86400,
        "failure_ttl": 7 * 86400,
        "on_failure": on_failure,
    }
