from __future__ import annotations

from datetime import datetime
from typing import Any, Dict

from app.database import SessionLocal, Job, JobStatus
from app.orchestrator import PipelineOrchestrator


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

