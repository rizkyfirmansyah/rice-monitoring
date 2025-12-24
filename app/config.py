"""Configuration management for the middleware application"""
from pydantic_settings import BaseSettings
from pydantic import ConfigDict
from typing import Optional
from pathlib import Path


class Settings(BaseSettings):
    """Application settings loaded from environment variables"""
    
    # Database
    DATABASE_URL: str = "postgresql://user:password@localhost:5432/rice_monitoring"
    
    # Paths to modules (now under app directory)
    SENTINEL_TOOLKIT_PATH: Optional[str] = None
    RS_MAPPER_PATH: Optional[str] = None
    RICE_MAPPER_PATH: Optional[str] = None
    
    # Base directories
    DATA_BASE_DIR: str = "/app/data"
    BALI_BASE_DIR: str = "/app/data"
    SENTINEL_DOWNLOADS_DIR: str = "/app/data/sentinel_downloads"
    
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
    # Backward-compatible single URL (older configs). Prefer the split URLs below.
    GEOSERVER_URL: Optional[str] = None  # e.g., http://localhost:8080/geoserver
    # Internal URL: used by containers to call GeoServer REST (Docker network DNS).
    # Example (docker-compose): http://geoserver:8080/geoserver
    GEOSERVER_INTERNAL_URL: Optional[str] = None
    # Public URL: used for UI links in the browser (host-accessible).
    # Example (Docker Desktop): http://localhost:8080/geoserver
    GEOSERVER_PUBLIC_URL: Optional[str] = None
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
        
        # Auto-detect SENTINEL_TOOLKIT_PATH if not set or not absolute
        if not self.SENTINEL_TOOLKIT_PATH:
            # Try different possible directory names; prefer the one that actually contains
            # the expected toolkit entry scripts under tests/ (used by the orchestrator).
            candidates = [app_dir / "sentinel_toolkit-main", app_dir / "sentinel_toolkit"]

            def toolkit_score(p: Path) -> int:
                score = 0
                if not p.exists():
                    return -1
                tests_dir = p / "tests"
                if tests_dir.is_dir():
                    score += 2
                if (tests_dir / "test_sentinel_collection.py").exists():
                    score += 5
                if (tests_dir / "test_hls.py").exists():
                    score += 5
                # Small bump if it looks like actual code is present
                if any(p.glob("**/*.py")):
                    score += 1
                return score

            best = max(candidates, key=toolkit_score)
            if best.exists():
                self.SENTINEL_TOOLKIT_PATH = str(best)
            else:
                # Default location (may be mounted in Docker)
                self.SENTINEL_TOOLKIT_PATH = str(app_dir / "sentinel_toolkit")
        elif not Path(self.SENTINEL_TOOLKIT_PATH).is_absolute():
            # If set but relative, make it absolute relative to app_dir
            potential_path = app_dir / self.SENTINEL_TOOLKIT_PATH
            if potential_path.exists():
                self.SENTINEL_TOOLKIT_PATH = str(potential_path)
        
        # Auto-detect RICE_MAPPER_PATH if not set
        if not self.RICE_MAPPER_PATH:
            # Try different possible directory names
            for dir_name in ["rice-mapper", "rice-mapper-main"]:
                potential_path = app_dir / dir_name
                if potential_path.exists():
                    self.RICE_MAPPER_PATH = str(potential_path)
                    break
            else:
                # Default to rice-mapper if not found
                self.RICE_MAPPER_PATH = str(app_dir / "rice-mapper")
        elif not Path(self.RICE_MAPPER_PATH).is_absolute():
            # If set but relative, make it absolute relative to app_dir
            potential_path = app_dir / self.RICE_MAPPER_PATH
            if potential_path.exists():
                self.RICE_MAPPER_PATH = str(potential_path)

        # Auto-detect RS_MAPPER_PATH if not set
        if not self.RS_MAPPER_PATH:
            for dir_name in ["rs-mapper", "rs-mapper-main"]:
                potential_path = app_dir / dir_name
                if potential_path.exists():
                    self.RS_MAPPER_PATH = str(potential_path)
                    break
            else:
                self.RS_MAPPER_PATH = str(app_dir / "rs-mapper")
        elif self.RS_MAPPER_PATH is not None and not Path(self.RS_MAPPER_PATH).is_absolute():
            potential_path = app_dir / self.RS_MAPPER_PATH
            if potential_path.exists():
                self.RS_MAPPER_PATH = str(potential_path)


settings = Settings()

