"""FastAPI application main entry point"""
from fastapi import FastAPI, Depends, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session
from typing import List, Optional, Dict
from pydantic import BaseModel
from datetime import datetime
from pathlib import Path

from app.database import Base, engine, get_db, Job, PipelineExecution, LogEntry, JobStatus
from app.orchestrator import PipelineOrchestrator
from app.config import settings

# Create tables on startup
Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="Rice Pipeline Middleware",
    description="Middleware API for orchestrating Sentinel data processing and rice paddy monitoring",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount static files for React frontend (if built)
frontend_build = Path("frontend/build")
if frontend_build.exists():
    app.mount("/static", StaticFiles(directory=str(frontend_build / "static")), name="static")


# Pydantic models for request/response
class JobCreate(BaseModel):
    job_type: str
    config: dict


class PipelineCreate(BaseModel):
    name: str
    steps: List[dict]


class JobResponse(BaseModel):
    id: int
    job_type: str
    status: str
    created_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error_message: Optional[str] = None
    
    class Config:
        from_attributes = True


class PipelineResponse(BaseModel):
    id: int
    pipeline_name: str
    status: str
    current_step: int
    created_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error_message: Optional[str] = None
    results: Optional[dict] = None
    
    class Config:
        from_attributes = True


class LogEntryResponse(BaseModel):
    id: int
    timestamp: datetime
    level: str
    module: Optional[str] = None
    logger_name: Optional[str] = None
    message: str
    exception: Optional[str] = None
    
    class Config:
        from_attributes = True


@app.get("/", response_class=HTMLResponse)
def root():
    """Root endpoint - serve frontend if available, otherwise return API info"""
    frontend_build = Path("frontend/build")
    index_file = frontend_build / "index.html"
    if index_file.exists():
        with open(index_file, "r") as f:
            return f.read()
    # Fallback if frontend not built
    return """
    <!DOCTYPE html>
    <html>
    <head><title>Rice Pipeline Middleware API</title></head>
    <body>
        <h1>Rice Pipeline Middleware API</h1>
        <p>Version: 1.0.0</p>
        <ul>
            <li><a href="/docs">API Documentation (Swagger)</a></li>
            <li><a href="/redoc">API Documentation (ReDoc)</a></li>
            <li><a href="/api/config">Configuration API</a></li>
            <li><a href="/config">Configuration UI</a></li>
        </ul>
        <p><em>To enable the configuration UI, run 'npm run build' in the frontend directory.</em></p>
    </body>
    </html>
    """


@app.get("/config", response_class=HTMLResponse)
def config_page():
    """Serve React frontend at /config route"""
    frontend_build = Path("frontend/build")
    index_file = frontend_build / "index.html"
    if index_file.exists():
        with open(index_file, "r") as f:
            return f.read()
    # Fallback if frontend not built
    return """
    <!DOCTYPE html>
    <html>
    <head><title>Configuration - Rice Monitoring</title></head>
    <body>
        <h1>Configuration Manager</h1>
        <p>Frontend not built. Please run 'npm run build' in the frontend directory.</p>
        <p><a href="/api/config">View Configuration API</a></p>
    </body>
    </html>
    """


@app.get("/health")
def health_check():
    """Health check endpoint"""
    return {"status": "healthy", "timestamp": datetime.utcnow().isoformat()}


@app.post("/api/jobs", response_model=JobResponse, status_code=201)
def create_job(
    job: JobCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """Create and execute a new job"""
    orchestrator = PipelineOrchestrator(db)
    job_obj = orchestrator.create_job(job.job_type, job.config)
    
    # Execute in background based on job type
    if job.job_type == "sentinel_download":
        background_tasks.add_task(
            orchestrator.execute_sentinel_download, 
            job_obj, 
            job.config
        )
    elif job.job_type == "rice_training":
        background_tasks.add_task(
            orchestrator.execute_rice_training, 
            job_obj, 
            job.config
        )
    elif job.job_type == "rice_inference":
        background_tasks.add_task(
            orchestrator.execute_rice_inference, 
            job_obj, 
            job.config
        )
    else:
        raise HTTPException(
            status_code=400, 
            detail=f"Unknown job type: {job.job_type}. Supported types: sentinel_download, rice_training, rice_inference"
        )
    
    return job_obj


@app.get("/api/jobs/{job_id}", response_model=JobResponse)
def get_job(job_id: int, db: Session = Depends(get_db)):
    """Get job status by ID"""
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@app.get("/api/jobs", response_model=List[JobResponse])
def list_jobs(
    skip: int = 0, 
    limit: int = 100,
    job_type: Optional[str] = None,
    status: Optional[str] = None,
    db: Session = Depends(get_db)
):
    """List all jobs with optional filtering"""
    query = db.query(Job)
    
    if job_type:
        query = query.filter(Job.job_type == job_type)
    if status:
        try:
            status_enum = JobStatus[status.upper()]
            query = query.filter(Job.status == status_enum)
        except KeyError:
            raise HTTPException(status_code=400, detail=f"Invalid status: {status}")
    
    jobs = query.order_by(Job.created_at.desc()).offset(skip).limit(limit).all()
    return jobs


@app.get("/api/jobs/{job_id}/logs", response_model=List[LogEntryResponse])
def get_job_logs(
    job_id: int,
    level: Optional[str] = None,
    limit: int = 1000,
    db: Session = Depends(get_db)
):
    """Get logs for a specific job"""
    # Verify job exists
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    
    query = db.query(LogEntry).filter(LogEntry.job_id == job_id)
    
    if level:
        try:
            from app.database import LogLevel
            level_enum = LogLevel[level.upper()]
            query = query.filter(LogEntry.level == level_enum)
        except KeyError:
            raise HTTPException(status_code=400, detail=f"Invalid log level: {level}")
    
    logs = query.order_by(LogEntry.timestamp.desc()).limit(limit).all()
    return logs


@app.delete("/api/jobs/{job_id}", status_code=204)
def cancel_job(job_id: int, db: Session = Depends(get_db)):
    """Cancel a pending or running job"""
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    
    if job.status in [JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED]:
        raise HTTPException(
            status_code=400, 
            detail=f"Cannot cancel job with status: {job.status.value}"
        )
    
    job.status = JobStatus.CANCELLED
    job.completed_at = datetime.utcnow()
    db.commit()
    
    return None


@app.post("/api/pipelines", response_model=PipelineResponse, status_code=201)
def create_pipeline(
    pipeline: PipelineCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """Create and execute a full pipeline"""
    orchestrator = PipelineOrchestrator(db)
    
    # Execute pipeline in background
    def execute_pipeline():
        orchestrator.execute_full_pipeline(pipeline.dict())
    
    background_tasks.add_task(execute_pipeline)
    
    # Create pipeline record (will be updated by background task)
    pipeline_obj = PipelineExecution(
        pipeline_name=pipeline.name,
        status=JobStatus.PENDING,
        steps=pipeline.steps
    )
    db.add(pipeline_obj)
    db.commit()
    db.refresh(pipeline_obj)
    
    return pipeline_obj


@app.get("/api/pipelines/{pipeline_id}", response_model=PipelineResponse)
def get_pipeline(pipeline_id: int, db: Session = Depends(get_db)):
    """Get pipeline status by ID"""
    pipeline = db.query(PipelineExecution).filter(PipelineExecution.id == pipeline_id).first()
    if not pipeline:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    return pipeline


@app.get("/api/pipelines", response_model=List[PipelineResponse])
def list_pipelines(
    skip: int = 0,
    limit: int = 100,
    status: Optional[str] = None,
    db: Session = Depends(get_db)
):
    """List all pipelines with optional filtering"""
    query = db.query(PipelineExecution)
    
    if status:
        try:
            status_enum = JobStatus[status.upper()]
            query = query.filter(PipelineExecution.status == status_enum)
        except KeyError:
            raise HTTPException(status_code=400, detail=f"Invalid status: {status}")
    
    pipelines = query.order_by(PipelineExecution.created_at.desc()).offset(skip).limit(limit).all()
    return pipelines


@app.get("/api/logs", response_model=List[LogEntryResponse])
def get_logs(
    module: Optional[str] = None,
    level: Optional[str] = None,
    job_id: Optional[int] = None,
    limit: int = 1000,
    skip: int = 0,
    db: Session = Depends(get_db)
):
    """Get logs with optional filtering"""
    query = db.query(LogEntry)
    
    if module:
        query = query.filter(LogEntry.module == module)
    if level:
        try:
            from app.database import LogLevel
            level_enum = LogLevel[level.upper()]
            query = query.filter(LogEntry.level == level_enum)
        except KeyError:
            raise HTTPException(status_code=400, detail=f"Invalid log level: {level}")
    if job_id:
        query = query.filter(LogEntry.job_id == job_id)
    
    logs = query.order_by(LogEntry.timestamp.desc()).offset(skip).limit(limit).all()
    return logs


# Environment Variable Management API
class EnvVarUpdate(BaseModel):
    key: str
    value: str


class EnvVarsResponse(BaseModel):
    variables: dict
    success: bool = True
    message: Optional[str] = None


@app.get("/api/config", response_model=EnvVarsResponse)
def get_config():
    """Get all environment variables from .env file"""
    import os
    
    env_file = Path(".env")
    env_vars = {}
    comments = []
    
    if env_file.exists():
        with open(env_file, "r") as f:
            for line in f:
                original_line = line
                line = line.strip()
                
                # Preserve comments
                if line.startswith("#"):
                    comments.append(original_line)
                    continue
                
                # Skip empty lines
                if not line:
                    continue
                
                # Parse variable
                if "=" in line:
                    # Handle cases where value might contain = sign
                    parts = line.split("=", 1)
                    if len(parts) == 2:
                        key = parts[0].strip()
                        value = parts[1].strip()
                        
                        # Remove quotes if present
                        if (value.startswith('"') and value.endswith('"')) or \
                           (value.startswith("'") and value.endswith("'")):
                            value = value[1:-1]
                        
                        env_vars[key] = value
    
    # Also include any environment variables that might be set but not in .env
    # This ensures we show all available variables
    for key in os.environ:
        if key not in env_vars:
            # Only include variables that look like our config vars
            if any(prefix in key.upper() for prefix in [
                'WORKDIR', 'DATA', 'BALI', 'GEOSTACK', 'HLS', 'POSTGRES', 
                'REDIS', 'API', 'RQ', 'LOG', 'SENTINEL', 'RICE', 'SUB_PROVINCE',
                'PROVINCE', 'SENSOR', 'FREQUENCY', 'INDEX', 'MERGER', 'COG',
                'SBATCH', 'PYTHON', 'BASE_ENV', 'REGENCIES', 'INFERENCE', 'GEOSERVER'
            ]):
                env_vars[key] = os.environ[key]
    
    return {"variables": env_vars}


@app.post("/api/config", response_model=EnvVarsResponse)
def update_config(updates: dict):
    """Update environment variables in .env file"""
    import re
    
    env_file = Path(".env")
    
    # Read existing file
    lines = []
    existing_vars = {}
    comments = []
    
    if env_file.exists():
        with open(env_file, "r") as f:
            for line in f:
                original_line = line
                stripped = line.strip()
                
                # Preserve comments and empty lines
                if not stripped or stripped.startswith("#"):
                    comments.append(original_line)
                    continue
                
                # Parse variable
                if "=" in stripped:
                    parts = stripped.split("=", 1)
                    if len(parts) == 2:
                        key = parts[0].strip()
                        value = parts[1].strip()
                        existing_vars[key] = {"value": value, "line": original_line}
    
    # Update with new values
    for key, value in updates.items():
        if key:  # Skip empty keys
            existing_vars[key] = {"value": str(value), "line": None}
    
    # Write updated file
    try:
        with open(env_file, "w") as f:
            # Write comments first
            for comment in comments:
                f.write(comment)
            
            # Write variables
            for key, var_info in sorted(existing_vars.items()):
                value = var_info["value"]
                # Escape special characters if needed
                if " " in value or "#" in value or "$" in value:
                    value = f'"{value}"'
                f.write(f"{key}={value}\n")
        
        return {
            "variables": {k: v["value"] for k, v in existing_vars.items()},
            "success": True,
            "message": "Configuration updated successfully"
        }
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to update configuration: {str(e)}"
        )


@app.get("/api/config/schema")
def get_config_schema():
    """Get schema/description of available environment variables"""
    # Read actual .env file to get current values as defaults
    env_file = Path(".env")
    current_values = {}
    
    if env_file.exists():
        with open(env_file, "r") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    parts = line.split("=", 1)
                    if len(parts) == 2:
                        key = parts[0].strip()
                        value = parts[1].strip()
                        # Remove quotes if present
                        if (value.startswith('"') and value.endswith('"')) or \
                           (value.startswith("'") and value.endswith("'")):
                            value = value[1:-1]
                        current_values[key] = value
    
    # Define detailed descriptions for important variables
    detailed_schema = {
        # Database Configuration
        "DATABASE_URL": {
            "description": "PostgreSQL database connection URL",
            "type": "string",
            "default": current_values.get("DATABASE_URL", "postgresql://rice_admin:rice_password@localhost:5432/rice_monitoring"),
            "required": False,
            "sensitive": True
        },
        "POSTGRES_USER": {
            "description": "PostgreSQL username",
            "type": "string",
            "default": current_values.get("POSTGRES_USER", "rice_admin"),
            "required": False
        },
        "POSTGRES_PASSWORD": {
            "description": "PostgreSQL password",
            "type": "string",
            "default": current_values.get("POSTGRES_PASSWORD", ""),
            "required": False,
            "sensitive": True
        },
        "POSTGRES_DB": {
            "description": "PostgreSQL database name",
            "type": "string",
            "default": current_values.get("POSTGRES_DB", "rice_monitoring"),
            "required": False
        },
        
        # Paths & Directories
        "WORKDIR_SENTINEL": {
            "description": "Base working directory for Sentinel toolkit",
            "type": "string",
            "default": current_values.get("WORKDIR_SENTINEL", "/app"),
            "required": False
        },
        "DATA_BASE_DIR": {
            "description": "Base directory for data storage",
            "type": "string",
            "default": current_values.get("DATA_BASE_DIR", "data"),
            "required": False
        },
        "BALI_BASE_DIR": {
            "description": "Base directory for Bali-specific data",
            "type": "string",
            "default": current_values.get("BALI_BASE_DIR", "data"),
            "required": False
        },
        "GEOSTACK_PATH": {
            "description": "Path to geostack library",
            "type": "string",
            "default": current_values.get("GEOSTACK_PATH", ""),
            "required": False
        },
        
        # GeoServer Configuration
        "GEOSERVER_URL": {
            "description": "GeoServer base URL (e.g., http://localhost:8080/geoserver)",
            "type": "string",
            "default": current_values.get("GEOSERVER_URL", "http://geoserver:8080/geoserver"),
            "required": False
        },
        "GEOSERVER_USERNAME": {
            "description": "GeoServer admin username",
            "type": "string",
            "default": current_values.get("GEOSERVER_USERNAME", "admin"),
            "required": False
        },
        "GEOSERVER_PASSWORD": {
            "description": "GeoServer admin password",
            "type": "string",
            "default": current_values.get("GEOSERVER_PASSWORD", "geoserver"),
            "required": False,
            "sensitive": True
        },
        "GEOSERVER_WORKSPACE": {
            "description": "GeoServer workspace name",
            "type": "string",
            "default": current_values.get("GEOSERVER_WORKSPACE", "rice_monitoring"),
            "required": False
        },
        "GEOSERVER_STORE_NAME": {
            "description": "GeoServer data store name",
            "type": "string",
            "default": current_values.get("GEOSERVER_STORE_NAME", "inference_store"),
            "required": False
        },
        
        # API Configuration
        "API_HOST": {
            "description": "API server host",
            "type": "string",
            "default": current_values.get("API_HOST", "0.0.0.0"),
            "required": False
        },
        "API_PORT": {
            "description": "API server port",
            "type": "integer",
            "default": current_values.get("API_PORT", "8000"),
            "required": False
        },
        "API_RELOAD": {
            "description": "Enable API auto-reload (development)",
            "type": "boolean",
            "default": current_values.get("API_RELOAD", "False"),
            "required": False
        },
        
        # Redis Configuration
        "REDIS_HOST": {
            "description": "Redis host",
            "type": "string",
            "default": current_values.get("REDIS_HOST", "localhost"),
            "required": False
        },
        "REDIS_PORT": {
            "description": "Redis port",
            "type": "integer",
            "default": current_values.get("REDIS_PORT", "6379"),
            "required": False
        },
        
        # Logging
        "LOG_LEVEL": {
            "description": "Logging level (DEBUG, INFO, WARNING, ERROR)",
            "type": "string",
            "default": current_values.get("LOG_LEVEL", "INFO"),
            "required": False
        }
    }
    
    # Build final schema: include all variables from .env with their current values
    final_schema = {}
    
    # First, add all variables from .env with generic descriptions if not in detailed_schema
    for key, value in current_values.items():
        if key in detailed_schema:
            # Use detailed description
            final_schema[key] = detailed_schema[key]
            # Update default with current value
            final_schema[key]["default"] = value
        else:
            # Generate generic description based on variable name
            description = key.replace("_", " ").title()
            var_type = "string"
            is_sensitive = any(sensitive_word in key.upper() for sensitive_word in ["PASSWORD", "SECRET", "KEY", "TOKEN", "URL"])
            
            # Try to infer type
            if key.endswith("_YEAR") or key.endswith("_PORT") or key.endswith("_DB") or "NUM" in key or "COUNT" in key:
                var_type = "integer"
            elif key.endswith("_THRESHOLD") or "RATIO" in key or "FRAC" in key:
                var_type = "float"
            elif key in ["API_RELOAD", "BALI_ERODE_PIXELS", "BALI_KEEP_DIRECTION", "BALI_ZERO_IS_NA"]:
                var_type = "boolean"
            
            final_schema[key] = {
                "description": description,
                "type": var_type,
                "default": value,
                "required": False,
                "sensitive": is_sensitive
            }
    
    # Also add variables from detailed_schema that might not be in .env yet
    for key, schema_info in detailed_schema.items():
        if key not in final_schema:
            final_schema[key] = schema_info
    
    return {"variables": final_schema}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",
        host=settings.API_HOST,
        port=settings.API_PORT,
        reload=settings.API_RELOAD
    )

