"""Custom logging handlers for PostgreSQL integration"""
import logging
import traceback
from datetime import datetime
from typing import Optional, Tuple
import os
from zoneinfo import ZoneInfo
from sqlalchemy.orm import Session

from app.database import LogEntry, LogLevel, SessionLocal


def _db_log_timezone() -> ZoneInfo:
    """
    Resolve timezone used for persisted log timestamps.
    Defaults to UTC+7 (Asia/Jakarta).
    """
    tz_name = (
        os.environ.get("LOG_TIMEZONE")
        or os.environ.get("DISPLAY_TIMEZONE")
        or os.environ.get("MASTER_PIPELINE_CRON_TIMEZONE")
        or "Asia/Jakarta"
    )
    try:
        return ZoneInfo(str(tz_name))
    except Exception:
        return ZoneInfo("Asia/Jakarta")


def _epoch_to_local_naive(epoch_seconds: float) -> datetime:
    """
    Convert epoch to configured local timezone, then store as naive datetime
    to match current DB schema (timestamp without timezone).
    """
    dt_local = datetime.fromtimestamp(epoch_seconds, tz=_db_log_timezone())
    return dt_local.replace(tzinfo=None)


class PostgreSQLHandler(logging.Handler):
    """
    Writes log lines to PostgreSQL.

    Uses a fresh DB session per emit when SessionLocal is available so long-running
    jobs (e.g. rice_mapper training) do not hold a single connection open across
    minutes of CPU work — avoiding idle timeouts and \"connection lost\" noise.
    """

    def __init__(self, db_session: Session, module_name: str = "unknown", job_id: Optional[int] = None):
        super().__init__()
        self.db_session = db_session
        self.module_name = module_name
        self.job_id = job_id

    def emit(self, record: logging.LogRecord):
        """Emit a log record to PostgreSQL"""
        session: Optional[Session] = None
        own_session = False
        try:
            if SessionLocal is not None:
                session = SessionLocal()
                own_session = True
            else:
                session = self.db_session
            if session is None:
                print("Failed to write log to PostgreSQL: no database session")
                return

            level_map = {
                logging.DEBUG: LogLevel.DEBUG,
                logging.INFO: LogLevel.INFO,
                logging.WARNING: LogLevel.WARNING,
                logging.ERROR: LogLevel.ERROR,
                logging.CRITICAL: LogLevel.CRITICAL,
            }

            log_entry = LogEntry(
                job_id=self.job_id,
                timestamp=_epoch_to_local_naive(record.created),
                level=level_map.get(record.levelno, LogLevel.INFO),
                module=self.module_name,
                logger_name=record.name,
                message=record.getMessage(),
                exception="".join(traceback.format_exception(*record.exc_info))
                if record.exc_info
                else None,
                extra_data={
                    "filename": record.filename,
                    "lineno": record.lineno,
                    "funcName": record.funcName,
                    "pathname": record.pathname,
                    "process": record.process,
                    "thread": record.thread,
                },
            )
            session.add(log_entry)
            session.commit()
        except Exception as e:
            try:
                if session is not None:
                    session.rollback()
            except Exception:
                pass
            print(f"Failed to write log to PostgreSQL: {e}")
            self.handleError(record)
        finally:
            if own_session and session is not None:
                try:
                    session.close()
                except Exception:
                    pass


def setup_logging(
    db_session: Session, 
    module_name: str, 
    job_id: Optional[int] = None,
    log_level: str = "INFO"
) -> Tuple[logging.Logger, logging.Logger]:
    """
    Setup stdlib logging for DB + console sinks.
    
    Args:
        db_session: SQLAlchemy database session
        module_name: Name of the module (e.g., 'sentinel_toolkit', 'rice_mapper')
        job_id: Optional job ID to associate logs with
        log_level: Logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL)
    
    Returns:
        Tuple of (standard_logger, logger_for_compatibility)
    """
    # Setup standard Python logging
    std_logger = logging.getLogger(module_name)
    std_logger.setLevel(getattr(logging, log_level.upper(), logging.INFO))
    
    # Remove existing handlers to avoid duplicates
    std_logger.handlers = []
    
    # Add PostgreSQL handler
    pg_handler = PostgreSQLHandler(db_session, module_name, job_id)
    pg_handler.setLevel(getattr(logging, log_level.upper(), logging.INFO))
    std_logger.addHandler(pg_handler)
    
    # Also add console handler for immediate feedback
    console_handler = logging.StreamHandler()
    console_handler.setLevel(getattr(logging, log_level.upper(), logging.INFO))
    formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )
    console_handler.setFormatter(formatter)
    std_logger.addHandler(console_handler)
    
    # Backward-compatible second return value for existing call sites.
    return std_logger, std_logger

