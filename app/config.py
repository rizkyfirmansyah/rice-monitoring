"""Configuration management for the middleware application"""
from pydantic_settings import BaseSettings
from pydantic import ConfigDict
from typing import Optional
from pathlib import Path


class Settings(BaseSettings):
    """Application settings loaded from environment variables"""
    
    # Database
    DATABASE_URL: str = "postgresql://user:password@postgres:5432/rice_monitoring"
    
    SENTINEL_TOOLKIT_PATH: Optional[str] = None
    RS_MAPPER_PATH: Optional[str] = None
    RICE_MAPPER_PATH: Optional[str] = None
    
    # Base directories
    DATA_BASE_DIR: str = "/app/data"
    BALI_BASE_DIR: str = "/app/data"
    SENTINEL_DOWNLOADS_DIR: str = "/app/data/intermediary/sentinel_downloads"
    # Max parallel workers for Sentinel-1 processing (SNAP GPT). Keep low to avoid RAM spikes.
    S1_MAX_WORKERS: int = 1
    # Number of concurrent Step 1 download threads (per collection group).
    STEP1_DOWNLOAD_WORKERS: int = 1
    # Number of parallel workers for S2 product downloads (within a month batch).
    S2_DOWNLOAD_WORKERS: int = 4
    # Number of parallel workers for S1 product downloads (within a month batch).
    S1_DOWNLOAD_WORKERS: int = 4
    # HLS via earthaccess: split date range into windows of this many days (0 = single window).
    HLS_DOWNLOAD_DATE_CHUNK_DAYS: int = 7
    # Wall-clock timeouts for NASA CMR search / LP DAAC download (seconds).
    HLS_SEARCH_TIMEOUT_SEC: int = 300
    HLS_DOWNLOAD_TIMEOUT_SEC: int = 3600
    HLS_WINDOW_MAX_RETRIES: int = 3

    # Stale / hung job detector (API-side APScheduler)
    STALE_JOB_DETECTOR_ENABLED: bool = True
    STALE_JOB_DETECTOR_INTERVAL_MINUTES: int = 5
    # Fail RUNNING jobs when no LogEntry activity for this many minutes.
    STALE_JOB_NO_LOG_MINUTES: int = 45
    STALE_JOB_NO_LOG_MINUTES_SENTINEL_DOWNLOAD: int = 30
    STALE_JOB_NO_LOG_MINUTES_RS_PREPROCESSING: int = 90
    STALE_JOB_NO_LOG_MINUTES_RICE_TRAINING: int = 120
    STALE_JOB_NO_LOG_MINUTES_RICE_INFERENCE: int = 90
    STALE_JOB_NO_LOG_MINUTES_GEOSERVER_PUBLISH: int = 45
    # Do not evaluate staleness until this many minutes after job start.
    STALE_JOB_START_GRACE_MINUTES: int = 10
    # Fail PENDING jobs never picked up by a worker (0 = disabled).
    STALE_JOB_PENDING_MINUTES: int = 0
    
    # API Configuration
    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8000
    API_RELOAD: bool = False
    
    # Redis Configuration
    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379
    REDIS_DB: int = 0
    REDIS_PASSWORD: Optional[str] = None
    REDIS_USERNAME: Optional[str] = None  # Redis 6+ ACL username (optional)
    REDIS_URL: Optional[str] = None  # Alternative: full Redis URL (overrides individual settings)
    
    # RQ Queue Configuration
    RQ_QUEUE_NAME: str = "default"

    # Master pipeline cron (API-side scheduler)
    # Runs the full master pipeline (steps 1→4) on an interval.
    MASTER_PIPELINE_CRON_ENABLED: bool = True
    MASTER_PIPELINE_CRON_INTERVAL_DAYS: int = 30
    MASTER_PIPELINE_CRON_HOUR: int = 1
    MASTER_PIPELINE_CRON_MINUTE: int = 0
    MASTER_PIPELINE_CRON_TIMEZONE: str = "UTC"
    
    # Logging
    LOG_LEVEL: str = "INFO"
    
    # GeoServer Configuration
    # Connection parts — compose builds INTERNAL/PUBLIC/UPSTREAM from these when URL vars are blank.
    GEOSERVER_HOST: str = "geoserver"
    GEOSERVER_PORT: int = 8080
    GEOSERVER_CONTEXT_PATH: str = "/geoserver"
    GEOSERVER_PUBLIC_SCHEME: str = "http"
    # Backward-compatible single URL (older configs). Prefer the split URLs below.
    GEOSERVER_URL: Optional[str] = None  # e.g., http://geoserver:8080/geoserver
    # Internal URL: used by containers to call GeoServer REST (Docker network DNS).
    GEOSERVER_INTERNAL_URL: Optional[str] = None
    # Public URL: used for UI links in the browser (host-accessible via nginx).
    GEOSERVER_PUBLIC_URL: Optional[str] = None
    GEOSERVER_PROXY_BASE_URL: Optional[str] = None
    GEOSERVER_USERNAME: Optional[str] = None  # GeoServer admin username
    GEOSERVER_PASSWORD: Optional[str] = None  # GeoServer admin password
    GEOSERVER_WORKSPACE: str = "rice_monitoring"  # Default workspace name
    GEOSERVER_STORE_NAME: str = "inference_store"  # Default data store name
    
    model_config = ConfigDict(
        env_file=".env",
        case_sensitive=True,
        extra="allow"  # Allow extra environment variables not defined in the model
    )
    
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # Resolve relative paths
        app_dir = Path(__file__).parent  # app directory

        # Back-compat: if SENTINEL_TOOLKIT_PATH is set but relative, normalize it.
        # We no longer auto-detect `app/sentinel_toolkit` (directory has been removed).
        if self.SENTINEL_TOOLKIT_PATH and not Path(self.SENTINEL_TOOLKIT_PATH).is_absolute():
            potential_path = app_dir / self.SENTINEL_TOOLKIT_PATH
            if potential_path.exists():
                self.SENTINEL_TOOLKIT_PATH = str(potential_path)
        
        # No more auto-detection for rice-mapper; the folder has been deprecated/removed.
        # If a user still sets RICE_MAPPER_PATH in their .env, we only normalize it to an absolute path.
        if self.RICE_MAPPER_PATH and not Path(self.RICE_MAPPER_PATH).is_absolute():
            potential_path = app_dir / self.RICE_MAPPER_PATH
            if potential_path.exists():
                self.RICE_MAPPER_PATH = str(potential_path)

        # Keep RS_MAPPER_PATH only for backward compatibility with older .env files.
        if self.RS_MAPPER_PATH is not None and self.RS_MAPPER_PATH and not Path(self.RS_MAPPER_PATH).is_absolute():
            potential_path = app_dir / self.RS_MAPPER_PATH
            if potential_path.exists():
                self.RS_MAPPER_PATH = str(potential_path)


settings = Settings()
