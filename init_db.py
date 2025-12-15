#!/usr/bin/env python3
"""Initialize the database with tables and PostGIS extension"""
from sqlalchemy import text
from app.database import init_db, engine
from app.config import settings

if __name__ == "__main__":
    print(f"Initializing database: {settings.DATABASE_URL}")
    try:
        # Enable PostGIS extension
        with engine.connect() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS postgis;"))
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS postgis_topology;"))
            conn.commit()
            print("PostGIS extensions enabled")
        
        # Initialize application tables
        init_db()
        print("Database initialized successfully!")
    except Exception as e:
        print(f"Error initializing database: {e}")
        raise

