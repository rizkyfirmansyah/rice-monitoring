#!/usr/bin/env python3
"""Run Sentinel data download module"""
import sys
import os
from pathlib import Path
from datetime import datetime

# Add the project root to the path
project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))

from app.database import SessionLocal, Job, JobStatus
from app.orchestrator import PipelineOrchestrator
from app.config import settings
import yaml

def create_download_config(
    workdir: str = None,
    bounds: list = None,
    years: list = None,
    months: list = None,
    collection: str = "s1",
    search_method: str = "intersect",
    overlap: float = 25.0,
    option: str = "fetch"
) -> dict:
    """Create a download configuration"""
    if workdir is None:
        workdir = str(Path(project_root) / settings.BALI_BASE_DIR / "sentinel_downloads")
    
    if bounds is None:
        # Default bounds for Bali, Indonesia
        bounds = [[114.431628, -8.061622], [115.712436, -8.849259]]
    
    if years is None:
        years = [2025]
    
    if months is None:
        months = list(range(1, 13))  # All months
    
    # Sentinel toolkit expects UPPERCASE keys (see app/sentinel_toolkit/tests/test_sentinel_collection.py)
    config = {
        "WORKDIR": workdir,
        "BOUNDS": bounds,
        "YEARS": years,
        "MONTHS": months,
        "COLLECTION": collection,
        "SEARCH_METHOD": search_method,
        "OVERLAP": overlap,
        # Keep option for orchestrator wrapper
        "option": option,
        # Also provide lowercase aliases for convenience
        "workdir": workdir,
        "bounds": bounds,
        "years": years,
        "months": months,
        "collection": collection,
        "search_method": search_method,
        "overlap": overlap,
    }
    
    return config

def main():
    """Run the download job"""
    print("=" * 60)
    print("Rice Monitoring Pipeline - Sentinel Download Module")
    print("=" * 60)
    
    # Check if database is set up
    if SessionLocal is None:
        print("\n❌ ERROR: Database not configured!")
        print("Please run setup_database.py first")
        sys.exit(1)
    
    # Check if sentinel toolkit path exists
    sentinel_path = Path(settings.SENTINEL_TOOLKIT_PATH)
    if not sentinel_path.exists():
        print(f"\n❌ ERROR: Sentinel toolkit not found at: {sentinel_path}")
        print("Please ensure the sentinel_toolkit module is in the app/ directory")
        sys.exit(1)
    
    print(f"\nSentinel Toolkit Path: {sentinel_path}")
    
    # Create download configuration
    # You can customize these parameters
    config = create_download_config(
        workdir=str(Path(project_root) / settings.BALI_BASE_DIR / "sentinel_downloads"),
        bounds=[[114.431628, -8.061622], [115.712436, -8.849259]],  # Bali bounds
        years=[2025],
        months=[1, 2, 3],  # First quarter
        collection="s1",
        search_method="intersect",
        overlap=25.0,
        option="fetch"  # or "metadata" to just get metadata
    )
    
    print("\nDownload Configuration:")
    print(f"  Working Directory: {config['WORKDIR']}")
    print(f"  Bounds: {config['BOUNDS']}")
    print(f"  Years: {config['YEARS']}")
    print(f"  Months: {config['MONTHS']}")
    print(f"  Collection: {config['COLLECTION']}")
    print(f"  Search Method: {config['SEARCH_METHOD']}")
    print(f"  Overlap: {config['OVERLAP']}%")
    print(f"  Option: {config['option']}")
    
    # Create working directory
    workdir = Path(config['workdir'])
    workdir.mkdir(parents=True, exist_ok=True)
    print(f"\n✅ Created working directory: {workdir}")
    
    # Create database session
    db = SessionLocal()
    
    try:
        # Create orchestrator
        orchestrator = PipelineOrchestrator(db)
        
        # Create job
        print("\nCreating download job...")
        job = orchestrator.create_job("sentinel_download", config)
        print(f"✅ Created job ID: {job.id}")
        
        # Execute job
        print("\nStarting download...")
        print("=" * 60)
        orchestrator.execute_sentinel_download(job, config)
        
        # Refresh job to get updated status
        db.refresh(job)
        
        print("=" * 60)
        print(f"\nJob Status: {job.status.value}")
        
        if job.status == JobStatus.COMPLETED:
            print("✅ Download completed successfully!")
        elif job.status == JobStatus.FAILED:
            print(f"❌ Download failed: {job.error_message}")
            sys.exit(1)
        else:
            print(f"⚠️  Download status: {job.status.value}")
        
    except Exception as e:
        print(f"\n❌ ERROR: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
    finally:
        db.close()

if __name__ == "__main__":
    main()



