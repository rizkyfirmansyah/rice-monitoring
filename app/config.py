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
    DATA_BASE_DIR: str = "data"
    BALI_BASE_DIR: Optional[str] = None
    
    # API Configuration
    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8000
    API_RELOAD: bool = False
    
    # Logging
    LOG_LEVEL: str = "INFO"
    
    # GeoServer Configuration
    GEOSERVER_URL: Optional[str] = None  # e.g., http://localhost:8080/geoserver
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
            # Try different possible directory names
            for dir_name in ["sentinel_toolkit", "sentinel_toolkit-main"]:
                potential_path = app_dir / dir_name
                if potential_path.exists():
                    self.SENTINEL_TOOLKIT_PATH = str(potential_path)
                    break
            else:
                # Default to sentinel_toolkit if not found
                self.SENTINEL_TOOLKIT_PATH = str(app_dir / "sentinel_toolkit")
        elif not Path(self.SENTINEL_TOOLKIT_PATH).is_absolute():
            # If set but relative, make it absolute relative to app_dir
            potential_path = app_dir / self.SENTINEL_TOOLKIT_PATH
            if potential_path.exists():
                self.SENTINEL_TOOLKIT_PATH = str(potential_path)
        
        # Auto-detect RICE_MAPPER_PATH if not set
        if not self.RICE_MAPPER_PATH:
            # Try different possible directory names
            for dir_name in ["wri-rice-mapper", "wri-rice-mapper-main"]:
                potential_path = app_dir / dir_name
                if potential_path.exists():
                    self.RICE_MAPPER_PATH = str(potential_path)
                    break
            else:
                # Default to wri-rice-mapper if not found
                self.RICE_MAPPER_PATH = str(app_dir / "wri-rice-mapper")
        elif not Path(self.RICE_MAPPER_PATH).is_absolute():
            # If set but relative, make it absolute relative to app_dir
            potential_path = app_dir / self.RICE_MAPPER_PATH
            if potential_path.exists():
                self.RICE_MAPPER_PATH = str(potential_path)

        # Auto-detect RS_MAPPER_PATH if not set
        if not self.RS_MAPPER_PATH:
            for dir_name in ["wri-rs-mapper", "wri-rs-mapper-main"]:
                potential_path = app_dir / dir_name
                if potential_path.exists():
                    self.RS_MAPPER_PATH = str(potential_path)
                    break
            else:
                self.RS_MAPPER_PATH = str(app_dir / "wri-rs-mapper")
        elif self.RS_MAPPER_PATH is not None and not Path(self.RS_MAPPER_PATH).is_absolute():
            potential_path = app_dir / self.RS_MAPPER_PATH
            if potential_path.exists():
                self.RS_MAPPER_PATH = str(potential_path)


settings = Settings()

