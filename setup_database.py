#!/usr/bin/env python3
"""Setup and initialize the database for the rice monitoring pipeline"""
import sys
from pathlib import Path

# Add the project root to the path
project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))

from app.database import init_db, engine, Base
from app.config import settings

def main():
    """Initialize the database"""
    print("=" * 60)
    print("Rice Monitoring Pipeline - Database Setup")
    print("=" * 60)
    print(f"\nDatabase URL: {settings.DATABASE_URL}")
    print("\nInitializing database tables...")
    
    try:
        if engine is None:
            print("\n❌ ERROR: Database engine not initialized!")
            print("Please check your DATABASE_URL in .env file")
            print("\nExample DATABASE_URL:")
            print("  DATABASE_URL=postgresql://user:password@localhost:5432/rice_monitoring")
            sys.exit(1)
        
        # Drop existing tables if they exist (for clean setup)
        # Uncomment the next line if you want to drop and recreate tables
        # Base.metadata.drop_all(bind=engine)
        
        # Create all tables
        Base.metadata.create_all(bind=engine)
        
        print("\n✅ Database initialized successfully!")
        print("\nCreated tables:")
        print("  - jobs (job execution records)")
        print("  - log_entries (application logs with foreign key to jobs)")
        print("  - pipeline_executions (pipeline execution records)")
        print("\nYou can now run the application and download modules.")
        
    except Exception as e:
        print(f"\n❌ ERROR: Failed to initialize database: {e}")
        print("\nTroubleshooting:")
        print("  1. Ensure PostgreSQL is running")
        print("  2. Check DATABASE_URL in .env file")
        print("  3. Ensure the database exists (create it if needed)")
        print("  4. Check database user permissions")
        print("\nIf tables already exist with old schema, you may need to:")
        print("  - Drop and recreate them (uncomment drop_all in setup_database.py)")
        print("  - Or use Alembic migrations to update the schema")
        sys.exit(1)

if __name__ == "__main__":
    main()

