"""Database models and connection setup"""
import enum
from datetime import datetime
from sqlalchemy import (
    create_engine, Column, Integer, String, DateTime, 
    Text, Float, JSON, Enum, Index, ForeignKey, BigInteger, UniqueConstraint
)
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, relationship
from app.config import settings

Base = declarative_base()


class JobStatus(enum.Enum):
    """Job execution status"""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class LogLevel(enum.Enum):
    """Log entry severity levels"""
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class Job(Base):
    """Job execution record"""
    __tablename__ = "jobs"
    
    id = Column(Integer, primary_key=True, index=True)
    pipeline_id = Column(Integer, ForeignKey("pipeline_executions.id"), nullable=True, index=True)
    job_type = Column(String(50), nullable=False, index=True)
    status = Column(Enum(JobStatus), default=JobStatus.PENDING, index=True)
    config = Column(JSON, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    error_message = Column(Text, nullable=True)
    job_metadata = Column(JSON, nullable=True)  # Renamed from 'metadata' to avoid SQLAlchemy conflict
    
    # Relationship to log entries
    logs = relationship("LogEntry", back_populates="job", cascade="all, delete-orphan")
    pipeline = relationship("PipelineExecution")


class ImageryFile(Base):
    """
    One row per downloaded imagery artifact.

    This enables Step 1 to skip downloads/processing when a file is already present,
    without relying solely on job-level cache keys.
    """

    __tablename__ = "imagery_files"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(Integer, ForeignKey("jobs.id"), nullable=True, index=True)

    # e.g. "HLSS30", "HLSL30", "ECO_L2T_STARS", "S1", "S2"
    collection = Column(String(32), nullable=False, index=True)

    # Basename, e.g. "HLS.S30....tif" or "S2A_MSIL2A....zip"
    filename = Column(String(512), nullable=False, index=True)

    # Absolute path inside container, e.g. "/app/data/sentinel_downloads/hls/2024/<file>"
    path = Column(Text, nullable=False)

    size_bytes = Column(BigInteger, nullable=True)
    status = Column(String(32), nullable=True, index=True)
    extra = Column(JSON, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, index=True)

    # Relationship to Job (optional)
    job = relationship("Job")

    __table_args__ = (
        # De-dupe globally by (collection, filename) — filenames already encode product+time+tile.
        UniqueConstraint("collection", "filename", name="uq_imagery_collection_filename"),
        Index("idx_imagery_collection_created", "collection", "created_at"),
    )


class PipelineArtifact(Base):
    """
    General artifact registry for pipeline outputs (Step 1/2/3/4).

    This is separate from `ImageryFile`:
    - `ImageryFile` = raw downloaded imagery artifacts (primarily Step 1)
    - `PipelineArtifact` = any produced files/directories across steps (merged rasters, parquet shards, final inference tifs, vectors, etc.)
    """

    __tablename__ = "pipeline_artifacts"

    id = Column(Integer, primary_key=True, index=True)
    pipeline_id = Column(Integer, ForeignKey("pipeline_executions.id"), nullable=True, index=True)
    job_id = Column(Integer, ForeignKey("jobs.id"), nullable=True, index=True)

    step_type = Column(String(64), nullable=True, index=True)  # e.g. sentinel_download, rs_preprocessing, rice_inference
    artifact_type = Column(String(64), nullable=True, index=True)  # e.g. "file", "dir", "tif", "parquet"
    collection = Column(String(32), nullable=True, index=True)  # optional (S1/S2/HLS etc.)

    filename = Column(String(512), nullable=False, index=True)
    path = Column(Text, nullable=False)
    size_bytes = Column(BigInteger, nullable=True)

    extra = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)

    __table_args__ = (
        UniqueConstraint("pipeline_id", "path", name="uq_pipeline_artifact_path"),
        Index("idx_pipeline_artifacts_step", "pipeline_id", "step_type", "created_at"),
    )


class LogEntry(Base):
    """Log entry stored in PostgreSQL"""
    __tablename__ = "log_entries"
    
    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(Integer, ForeignKey("jobs.id"), nullable=True, index=True)
    timestamp = Column(DateTime, default=datetime.utcnow, index=True)
    level = Column(Enum(LogLevel), nullable=False, index=True)
    module = Column(String(100), nullable=True, index=True)
    logger_name = Column(String(200), nullable=True)
    message = Column(Text, nullable=False)
    exception = Column(Text, nullable=True)
    extra_data = Column(JSON, nullable=True)
    
    # Relationship to job
    job = relationship("Job", back_populates="logs")
    
    # Indexes for common queries
    __table_args__ = (
        Index('idx_logs_job_timestamp', 'job_id', 'timestamp'),
        Index('idx_logs_module_level', 'module', 'level', 'timestamp'),
    )


class PipelineExecution(Base):
    """Full pipeline execution record"""
    __tablename__ = "pipeline_executions"
    
    id = Column(Integer, primary_key=True, index=True)
    pipeline_name = Column(String(100), nullable=False, index=True)
    status = Column(Enum(JobStatus), default=JobStatus.PENDING, index=True)
    steps = Column(JSON, nullable=False)
    current_step = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    error_message = Column(Text, nullable=True)
    results = Column(JSON, nullable=True)


class ConfigVar(Base):
    """
    Runtime configuration variables stored in Postgres.

    This is intended to replace using `.env` as a mutable runtime store.
    """

    __tablename__ = "config_vars"

    key = Column(String(255), primary_key=True)
    value = Column(Text, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, index=True)


class PlatformUser(Base):
    """
    Application login accounts managed from Role Management.

    Passwords are stored as salted PBKDF2-SHA256 hashes (never plaintext).
    """

    __tablename__ = "platform_users"

    id = Column(String(64), primary_key=True)
    username = Column(String(128), nullable=False, unique=True, index=True)
    password_hash = Column(Text, nullable=False)
    role = Column(String(32), nullable=False, default="administrator", index=True)
    role_name = Column(String(128), nullable=False, default="Administrator")
    is_system = Column(Integer, nullable=False, default=0)  # 0/1 for broad DB compatibility
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, index=True)


# Database engine and session
try:
    engine = create_engine(
        settings.DATABASE_URL,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20
    )
except Exception as e:
    print(f"Warning: Could not create database engine: {e}")
    engine = None

if engine:
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
else:
    SessionLocal = None


def get_db():
    """Dependency for getting database session"""
    if SessionLocal is None:
        raise RuntimeError("Database not configured. Please check DATABASE_URL in .env")
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    """Initialize database tables"""
    if engine is None:
        raise RuntimeError("Database engine not initialized. Please check DATABASE_URL in .env")
    Base.metadata.create_all(bind=engine)
