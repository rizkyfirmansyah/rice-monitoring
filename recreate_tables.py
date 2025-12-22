#!/usr/bin/env python3
"""Drop and recreate database tables with correct schema"""
import sys
from pathlib import Path

# Add the project root to the path
project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))

from app.database import init_db, engine, Base
from app.config import settings

def main():
    """Drop and recreate all database tables"""
    print("=" * 60)
    print("Rice Monitoring Pipeline - Recreate Database Tables")
    print("=" * 60)
    print(f"\nDatabase URL: {settings.DATABASE_URL}")
    
    try:
        if engine is None:
            print("\n❌ ERROR: Database engine not initialized!")
            print("Please check your DATABASE_URL in .env file")
            sys.exit(1)
        
        print("\n⚠️  WARNING: This will DROP all existing tables!")
        print("All data in the following tables will be lost:")
        print("  - jobs")
        print("  - log_entries")
        print("  - pipeline_executions")
        
        response = input("\nDo you want to continue? (yes/no): ")
        if response.lower() not in ['yes', 'y']:
            print("Cancelled.")
            sys.exit(0)
        
        print("\nDropping existing tables...")
        Base.metadata.drop_all(bind=engine)
        print("✅ Tables dropped successfully")
        
        print("\nCreating new tables with correct schema...")
        Base.metadata.create_all(bind=engine)
        
        print("\n✅ Database tables recreated successfully!")
        print("\nCreated tables:")
        print("  - jobs (job execution records)")
        print("  - log_entries (application logs with foreign key to jobs)")
        print("  - pipeline_executions (pipeline execution records)")
        print("\nYou can now run the application and download modules.")
        
    except Exception as e:
        print(f"\n❌ ERROR: Failed to recreate tables: {e}")
        import traceback
        traceback.print_exc()
        print("\nTroubleshooting:")
        print("  1. Ensure PostgreSQL is running")
        print("  2. Check DATABASE_URL in .env file")
        print("  3. Ensure the database exists")
        print("  4. Check database user permissions")
        sys.exit(1)

if __name__ == "__main__":
    main()




