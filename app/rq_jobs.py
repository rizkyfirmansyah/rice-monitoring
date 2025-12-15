"""RQ job functions for all modules"""
import os
import sys
from pathlib import Path
from typing import Dict, Any
from datetime import datetime
from rq import get_current_job
from sqlalchemy.orm import Session

from app.database import Job, JobStatus, SessionLocal
from app.orchestrator import PipelineOrchestrator
from app.logging_handler import setup_logging
from app.config import settings


def get_db_session() -> Session:
    """Get database session for RQ jobs"""
    return SessionLocal()


def update_job_status(job_id: int, status: JobStatus, error_message: str = None, metadata: dict = None):
    """Update job status in database"""
    db = get_db_session()
    try:
        job = db.query(Job).filter(Job.id == job_id).first()
        if job:
            job.status = status
            if status == JobStatus.RUNNING and not job.started_at:
                job.started_at = datetime.utcnow()
            if status in [JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED]:
                job.completed_at = datetime.utcnow()
            if error_message:
                job.error_message = error_message
            if metadata:
                job.job_metadata = metadata
            db.commit()
    finally:
        db.close()


def execute_sentinel_download_job(job_id: int, config: Dict[str, Any]):
    """RQ job function for Sentinel download"""
    rq_job = get_current_job()
    db = get_db_session()
    
    try:
        job = db.query(Job).filter(Job.id == job_id).first()
        if not job:
            raise ValueError(f"Job {job_id} not found")
        
        orchestrator = PipelineOrchestrator(db)
        orchestrator.execute_sentinel_download(job, config)
        
    except Exception as e:
        update_job_status(job_id, JobStatus.FAILED, str(e))
        raise
    finally:
        db.close()


def execute_rs_preprocessing_job(job_id: int, config: Dict[str, Any]):
    """RQ job function for RS preprocessing"""
    rq_job = get_current_job()
    db = get_db_session()
    
    try:
        job = db.query(Job).filter(Job.id == job_id).first()
        if not job:
            raise ValueError(f"Job {job_id} not found")
        
        orchestrator = PipelineOrchestrator(db)
        orchestrator.execute_rs_preprocessing(job, config)
        
    except Exception as e:
        update_job_status(job_id, JobStatus.FAILED, str(e))
        raise
    finally:
        db.close()


def execute_rice_training_job(job_id: int, config: Dict[str, Any]):
    """RQ job function for rice training"""
    rq_job = get_current_job()
    db = get_db_session()
    
    try:
        job = db.query(Job).filter(Job.id == job_id).first()
        if not job:
            raise ValueError(f"Job {job_id} not found")
        
        orchestrator = PipelineOrchestrator(db)
        orchestrator.execute_rice_training(job, config)
        
    except Exception as e:
        update_job_status(job_id, JobStatus.FAILED, str(e))
        raise
    finally:
        db.close()


def execute_rice_inference_job(job_id: int, config: Dict[str, Any]):
    """RQ job function for rice inference"""
    rq_job = get_current_job()
    db = get_db_session()
    
    try:
        job = db.query(Job).filter(Job.id == job_id).first()
        if not job:
            raise ValueError(f"Job {job_id} not found")
        
        orchestrator = PipelineOrchestrator(db)
        orchestrator.execute_rice_inference(job, config)
        
    except Exception as e:
        update_job_status(job_id, JobStatus.FAILED, str(e))
        raise
    finally:
        db.close()

