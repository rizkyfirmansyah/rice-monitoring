#!/usr/bin/env python3
"""Run Remote Sensing preprocessing module (mosaicking, indices, merging)"""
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

def create_preprocessing_config(
    workdir: str = None,
    year: int = 2024,
    sensor: str = "sentinel30",  # or "landsat30"
    frequency: int = 30,
    overlap: bool = False,
    index: str = "NDVI",
    steps: list = None
) -> dict:
    """Create a preprocessing configuration"""
    if workdir is None:
        workdir = str(Path(project_root) / settings.DATA_BASE_DIR / "optical_data")
    
    if steps is None:
        steps = ["mosaic", "indices", "merge", "count_valid"]
    
    config = {
        "workdir": workdir,
        "year": year,
        "sensor": sensor,
        "frequency": frequency,
        "overlap": overlap,
        "index": index,
        "steps": steps,
        "outdir": "mosaic_optical/merged_L30_S30",
        "env": {
            "workdir": workdir
        }
    }
    
    return config

def main():
    """Run the preprocessing job"""
    print("=" * 60)
    print("Rice Monitoring Pipeline - RS Preprocessing Module")
    print("=" * 60)
    
    # Check if database is set up
    if SessionLocal is None:
        print("\n❌ ERROR: Database not configured!")
        print("Please run setup_database.py first")
        sys.exit(1)
    
    # Check if RS mapper path exists
    rs_path = Path(settings.RS_MAPPER_PATH)
    if not rs_path.exists():
        print(f"\n❌ ERROR: RS mapper not found at: {rs_path}")
        print("Please ensure the wri-rs-mapper module is in the app/ directory")
        sys.exit(1)
    
    print(f"\nRS Mapper Path: {rs_path}")
    
    # Create preprocessing configuration
    # You can customize these parameters
    config = create_preprocessing_config(
        workdir=str(Path(project_root) / settings.DATA_BASE_DIR / "optical_data"),
        year=2024,
        sensor="sentinel30",  # or "landsat30"
        frequency=30,
        overlap=False,
        index="NDVI",
        steps=["mosaic", "indices", "merge", "count_valid"]
    )
    
    print("\nPreprocessing Configuration:")
    print(f"  Working Directory: {config['workdir']}")
    print(f"  Year: {config['year']}")
    print(f"  Sensor: {config['sensor']}")
    print(f"  Frequency: {config['frequency']} days")
    print(f"  Overlap: {config['overlap']}")
    print(f"  Index: {config['index']}")
    print(f"  Steps: {config['steps']}")
    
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
        print("\nCreating preprocessing job...")
        job = orchestrator.create_job("rs_preprocessing", config)
        print(f"✅ Created job ID: {job.id}")
        
        # Execute job
        print("\nStarting preprocessing...")
        print("=" * 60)
        orchestrator.execute_rs_preprocessing(job, config)
        
        # Refresh job to get updated status
        db.refresh(job)
        
        print("=" * 60)
        print(f"\nJob Status: {job.status.value}")
        
        if job.status == JobStatus.COMPLETED:
            print("✅ Preprocessing completed successfully!")
        elif job.status == JobStatus.FAILED:
            print(f"❌ Preprocessing failed: {job.error_message}")
            sys.exit(1)
        else:
            print(f"⚠️  Preprocessing status: {job.status.value}")
        
    except Exception as e:
        print(f"\n❌ ERROR: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
    finally:
        db.close()

if __name__ == "__main__":
    main()



