#!/usr/bin/env python3
"""
One-off migration for merged rasters from legacy layout to reference-compatible layout.

Legacy:
  <base>/<outdir>/<frequency>day/merged_<INDEX>_<YEAR>_doyXXX.tif
  <base>/<outdir>/overlap_<frequency*2>day/merged_<INDEX>_<YEAR>_doyXXX.tif

Reference-compatible target:
  <base>/<outdir>/<frequency>day/<YEAR>/merged_<INDEX>_<YEAR>_doyXXX.tif
  <base>/<outdir>/overlap/<frequency*2>day/<YEAR>/merged_<INDEX>_<YEAR>_doyXXX.tif
"""

from __future__ import annotations

import argparse
import re
import shutil
from pathlib import Path
from typing import Iterable, Tuple


FILENAME_RE = re.compile(r"^merged_[A-Za-z0-9]+_(\d{4})_doy\d{3}\.tif$")


def _iter_legacy_files(path: Path) -> Iterable[Path]:
    if not path.exists():
        return []
    return sorted(path.glob("merged_*_*_doy*.tif"))


def _extract_year(name: str) -> str:
    m = FILENAME_RE.match(name)
    if not m:
        raise ValueError(f"Cannot infer year from filename: {name}")
    return m.group(1)


def _migrate_one(src: Path, dst: Path, *, dry_run: bool) -> str:
    if dst.exists():
        return f"skip-exists: {dst}"
    if dry_run:
        return f"dry-run: {src} -> {dst}"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return f"moved: {src} -> {dst}"


def _legacy_dirs(base: Path, outdir: str, frequency: int, overlap: bool) -> Tuple[Path, Path]:
    root = base / outdir
    legacy = root / (f"overlap_{frequency * 2}day" if overlap else f"{frequency}day")
    target = root / "overlap" / f"{frequency * 2}day" if overlap else root / f"{frequency}day"
    return legacy, target


def main() -> None:
    parser = argparse.ArgumentParser(description="Migrate legacy merged_* layout to year-subfolder layout.")
    parser.add_argument("--base-dir", default="/app/data", help="Base directory (typically BALI_BASE_DIR)")
    parser.add_argument("--outdir", default="mosaic_imageries", help="Merge outdir root")
    parser.add_argument("--frequency", type=int, default=30, help="Frequency in days")
    parser.add_argument("--overlap", action="store_true", help="Migrate overlap_<2*frequency>day layout")
    parser.add_argument("--dry-run", action="store_true", help="Show actions without moving files")
    args = parser.parse_args()

    base = Path(args.base_dir)
    legacy_dir, target_root = _legacy_dirs(base, str(args.outdir), int(args.frequency), bool(args.overlap))

    files = list(_iter_legacy_files(legacy_dir))
    if not files:
        print(f"No legacy files found in {legacy_dir}")
        return

    moved = 0
    skipped = 0
    errored = 0
    for src in files:
        try:
            year = _extract_year(src.name)
            dst = target_root / year / src.name
            msg = _migrate_one(src, dst, dry_run=bool(args.dry_run))
            print(msg)
            if msg.startswith("moved:"):
                moved += 1
            elif msg.startswith("skip-exists:"):
                skipped += 1
        except Exception as exc:
            errored += 1
            print(f"error: {src}: {exc}")

    print(
        f"done: scanned={len(files)} moved={moved} skipped={skipped} "
        f"errors={errored} mode={'dry-run' if args.dry_run else 'apply'}"
    )


if __name__ == "__main__":
    main()
