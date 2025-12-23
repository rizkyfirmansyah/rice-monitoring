"""Custom logging handlers for PostgreSQL integration"""
import logging
import traceback
from datetime import datetime
from typing import Optional, Dict, Any, Tuple
from loguru import logger as loguru_logger
from sqlalchemy.orm import Session

from app.database import LogEntry, LogLevel


class PostgreSQLHandler(logging.Handler):
    """Custom logging handler that writes to PostgreSQL"""
    
    def __init__(self, db_session: Session, module_name: str = "unknown", job_id: Optional[int] = None):
        super().__init__()
        self.db_session = db_session
        self.module_name = module_name
        self.job_id = job_id
        
    def emit(self, record: logging.LogRecord):
        """Emit a log record to PostgreSQL"""
        try:
            # Map Python logging levels to our LogLevel enum
            level_map = {
                logging.DEBUG: LogLevel.DEBUG,
                logging.INFO: LogLevel.INFO,
                logging.WARNING: LogLevel.WARNING,
                logging.ERROR: LogLevel.ERROR,
                logging.CRITICAL: LogLevel.CRITICAL,
            }
            
            log_entry = LogEntry(
                job_id=self.job_id,
                timestamp=datetime.fromtimestamp(record.created),
                level=level_map.get(record.levelno, LogLevel.INFO),
                module=self.module_name,
                logger_name=record.name,
                message=record.getMessage(),
            # record.exc_info is a (type, value, traceback) tuple; format_exception expects them unpacked
            exception=''.join(traceback.format_exception(*record.exc_info)) if record.exc_info else None,
                extra_data={
                    "filename": record.filename,
                    "lineno": record.lineno,
                    "funcName": record.funcName,
                    "pathname": record.pathname,
                    "process": record.process,
                    "thread": record.thread,
                }
            )
            self.db_session.add(log_entry)
            self.db_session.commit()
        except Exception as e:
            # Rollback on error and fallback to console
            try:
                self.db_session.rollback()
            except Exception:
                pass
            # Fallback to console logging
            print(f"Failed to write log to PostgreSQL: {e}")
            self.handleError(record)


class LoguruPostgreSQLSink:
    """Loguru sink that writes to PostgreSQL"""
    
    def __init__(self, db_session: Session, module_name: str = "unknown", job_id: Optional[int] = None):
        self.db_session = db_session
        self.module_name = module_name
        self.job_id = job_id
        
    def __call__(self, message):
        """Handle loguru message"""
        try:
            record = message.record
            
            # Map loguru levels to our LogLevel enum
            level_map = {
                "TRACE": LogLevel.DEBUG,
                "DEBUG": LogLevel.DEBUG,
                "INFO": LogLevel.INFO,
                "SUCCESS": LogLevel.INFO,
                "WARNING": LogLevel.WARNING,
                "ERROR": LogLevel.ERROR,
                "CRITICAL": LogLevel.CRITICAL,
            }
            
            log_entry = LogEntry(
                job_id=self.job_id,
                timestamp=datetime.fromtimestamp(record["time"].timestamp()),
                level=level_map.get(record["level"].name, LogLevel.INFO),
                module=self.module_name,
                logger_name=record["name"],
                message=str(message),
                exception=str(record["exception"]) if record.get("exception") else None,
                extra_data={
                    "file": record.get("file", {}).get("name") if isinstance(record.get("file"), dict) else None,
                    "line": record.get("line"),
                    "function": record.get("function"),
                    "process": record.get("process", {}).get("id") if isinstance(record.get("process"), dict) else None,
                    "thread": record.get("thread", {}).get("id") if isinstance(record.get("thread"), dict) else None,
                }
            )
            self.db_session.add(log_entry)
            self.db_session.commit()
        except Exception as e:
            # Rollback on error
            try:
                self.db_session.rollback()
            except Exception:
                pass
            # Fallback to console
            print(f"Failed to write loguru log to PostgreSQL: {e}")


def setup_logging(
    db_session: Session, 
    module_name: str, 
    job_id: Optional[int] = None,
    log_level: str = "INFO"
) -> Tuple[logging.Logger, Any]:
    """
    Setup logging for both standard logging and loguru
    
    Args:
        db_session: SQLAlchemy database session
        module_name: Name of the module (e.g., 'sentinel_toolkit', 'rice_mapper')
        job_id: Optional job ID to associate logs with
        log_level: Logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL)
    
    Returns:
        Tuple of (standard_logger, loguru_logger)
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
    
    # Setup loguru
    loguru_logger.remove()  # Remove default handler
    
    # Add PostgreSQL sink
    loguru_logger.add(
        LoguruPostgreSQLSink(db_session, module_name, job_id),
        level=log_level.upper(),
        format="{time:YYYY-MM-DD HH:mm:ss} | {level} | {name} | {message}",
        filter=lambda record: record["level"].name in ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
    )
    
    # Also add console sink
    loguru_logger.add(
        lambda msg: print(msg, end=""),
        level=log_level.upper(),
        format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan> | <level>{message}</level>",
    )
    
    return std_logger, loguru_logger

