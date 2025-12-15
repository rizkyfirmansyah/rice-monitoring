#!/usr/bin/env python3
"""
Setup script to move modules into monitoring-rice/app directory
"""
import shutil
import sys
from pathlib import Path

def move_modules():
    """Move sentinel_toolkit-main and wri-rice-mapper-main into app/"""
    script_dir = Path(__file__).parent
    app_dir = script_dir / "app"
    parent_dir = script_dir.parent
    
    # Source directories
    sentinel_source = parent_dir / "sentinel_toolkit-main"
    rice_source = parent_dir / "wri-rice-mapper-main"
    
    # Destination directories
    sentinel_dest = app_dir / "sentinel_toolkit-main"
    rice_dest = app_dir / "wri-rice-mapper-main"
    
    print("Moving modules into monitoring-rice/app/...")
    print(f"App directory: {app_dir}")
    print()
    
    # Move sentinel_toolkit-main
    if sentinel_source.exists():
        if sentinel_dest.exists():
            response = input(f"{sentinel_dest} already exists. Overwrite? (y/n): ")
            if response.lower() != 'y':
                print(f"Skipping {sentinel_source.name}")
            else:
                shutil.rmtree(sentinel_dest)
                shutil.move(str(sentinel_source), str(sentinel_dest))
                print(f"✓ Moved {sentinel_source.name} to {sentinel_dest}")
        else:
            shutil.move(str(sentinel_source), str(sentinel_dest))
            print(f"✓ Moved {sentinel_source.name} to {sentinel_dest}")
    else:
        print(f"⚠ {sentinel_source} not found. Skipping.")
    
    # Move wri-rice-mapper-main
    if rice_source.exists():
        if rice_dest.exists():
            response = input(f"{rice_dest} already exists. Overwrite? (y/n): ")
            if response.lower() != 'y':
                print(f"Skipping {rice_source.name}")
            else:
                shutil.rmtree(rice_dest)
                shutil.move(str(rice_source), str(rice_dest))
                print(f"✓ Moved {rice_source.name} to {rice_dest}")
        else:
            shutil.move(str(rice_source), str(rice_dest))
            print(f"✓ Moved {rice_source.name} to {rice_dest}")
    else:
        print(f"⚠ {rice_source} not found. Skipping.")
    
    print()
    print("Verifying setup...")
    
    # Verify
    if sentinel_dest.exists():
        print(f"✓ {sentinel_dest.name} is in place")
    else:
        print(f"✗ {sentinel_dest.name} is missing")
    
    if rice_dest.exists():
        print(f"✓ {rice_dest.name} is in place")
    else:
        print(f"✗ {rice_dest.name} is missing")
    
    print()
    print("Setup complete!")
    print()
    print("Next steps:")
    print("1. Install dependencies: pip install -r requirements.txt")
    print("2. Configure .env file with your settings")
    print("3. Initialize database: python init_db.py")
    print("4. Start the server: python run.py")

if __name__ == "__main__":
    try:
        move_modules()
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

