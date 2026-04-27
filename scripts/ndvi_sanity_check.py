#!/usr/bin/env python3
"""
Read-only NDVI sanity check for inference preflight.

Usage:
  python scripts/ndvi_sanity_check.py --parquet /app/data/ndvi/Tabanan_ndvi.parquet
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Check NDVI parquet has finite values.")
    parser.add_argument(
        "--parquet",
        default="/app/data/ndvi/Tabanan_ndvi.parquet",
        help="Path to NDVI inference parquet.",
    )
    args = parser.parse_args()

    p = Path(str(args.parquet))
    stats = {
        "path": str(p),
        "exists": p.exists(),
        "rows": 0,
        "bands": 0,
        "finite_any_rows": 0,
        "finite_total": 0,
    }
    if not p.exists():
        print(json.dumps(stats, indent=2))
        print("NDVI sanity check FAILED: parquet file does not exist.", file=sys.stderr)
        return 2

    try:
        import numpy as np
        import pyarrow.dataset as ds

        d = ds.dataset(str(p), format="parquet")
        cols = [c for c in (d.schema.names or []) if str(c).startswith("ndvi_b")]
        stats["bands"] = int(len(cols))
        if cols:
            t = d.to_table(columns=cols).to_pandas()
            stats["rows"] = int(len(t))
            if stats["rows"] > 0:
                arr = t.to_numpy(dtype="float32")
                finite = np.isfinite(arr)
                stats["finite_total"] = int(finite.sum())
                stats["finite_any_rows"] = int(finite.any(axis=1).sum())
    except Exception as e:
        print(json.dumps(stats, indent=2))
        print(f"NDVI sanity check FAILED: unable to read parquet ({e}).", file=sys.stderr)
        return 2

    print(json.dumps(stats, indent=2))
    if stats["finite_any_rows"] <= 0:
        print(
            "NDVI sanity check FAILED: finite_any_rows == 0. "
            "Abort inference and rebuild NDVI prep (run_ndvi=true).",
            file=sys.stderr,
        )
        return 2

    print("NDVI sanity check OK: finite NDVI values detected.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
