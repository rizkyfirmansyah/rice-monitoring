#!/usr/bin/env python3
"""
One-shot migration: flatten /app/data (or local data/) into the five-root layout.

  boundaries/     (unchanged)
  intermediary/   downloads, mosaics, indices, S1/S2 stacks, cache
  results/        inference, phenology, run shards (unchanged container)
  reference/      models, pairs index, district fractions, training samples, s1 parquet
  logs/           (unchanged)

Usage:
  python scripts/migrate_data_five_root_layout.py [--base data] [--dry-run]
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

INTERMEDIARY_MOVES = (
    "sentinel_downloads",
    "mosaic_imageries",
    "merged_L30_S30",
    "ndvi",
    "lswi",
    "s2_l2a_ndvi",
    "L30",
    "S30",
    "S1A",
    "S1A_template",
    "S2A",
    "S2",
    "cache",
    "imageries",
)

REFERENCE_FROM_RESULTS = (
    "model",
    "models_v4",
    "pairs_index.csv",
    "district_rice_frac_IND_4.json",
    "district_rice_frac_IND_3.json",
)


def _move(src: Path, dst: Path, *, dry_run: bool) -> str:
    if not src.exists():
        return f"skip missing {src}"
    if dst.exists():
        return f"skip exists {dst}"
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dry_run:
        return f"DRY  {src} -> {dst}"
    shutil.move(str(src), str(dst))
    return f"MOVE {src} -> {dst}"


def migrate(base: Path, *, dry_run: bool) -> list[str]:
    logs: list[str] = []
    intermediary = base / "intermediary"
    reference = base / "reference"
    results = base / "results"

    for name in ("boundaries", "intermediary", "results", "reference", "logs"):
        p = base / name
        if dry_run:
            logs.append(f"DRY  mkdir {p}")
        else:
            p.mkdir(parents=True, exist_ok=True)

    for name in INTERMEDIARY_MOVES:
        logs.append(_move(base / name, intermediary / name, dry_run=dry_run))

    # Nested legacy data/ → reference (s1_pixels parquet, season plots, etc.)
    legacy_data = base / "data"
    if legacy_data.exists() and legacy_data.is_dir():
        for child in sorted(legacy_data.iterdir()):
            if child.name.startswith("."):
                continue
            logs.append(_move(child, reference / child.name, dry_run=dry_run))
        if not dry_run and legacy_data.exists() and not any(legacy_data.iterdir()):
            legacy_data.rmdir()
            logs.append(f"RMDIR {legacy_data}")

    # training/ → reference/training
    logs.append(_move(base / "training", reference / "training", dry_run=dry_run))

    # Selected results artifacts → reference/
    if results.exists():
        for name in REFERENCE_FROM_RESULTS:
            logs.append(_move(results / name, reference / name, dry_run=dry_run))
        # AOI-scoped pairs_index_*.csv
        for p in sorted(results.glob("pairs_index_*.csv")):
            logs.append(_move(p, reference / p.name, dry_run=dry_run))

    return logs


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--base",
        default="data",
        help="Data volume root (default: ./data relative to CWD)",
    )
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    base = Path(args.base).expanduser().resolve()
    if not base.exists():
        raise SystemExit(f"Base directory does not exist: {base}")
    for line in migrate(base, dry_run=bool(args.dry_run)):
        print(line)


if __name__ == "__main__":
    main()
