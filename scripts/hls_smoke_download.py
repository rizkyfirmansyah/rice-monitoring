#!/usr/bin/env python3
"""
Smoke-test HLS download through app.services.hls_download.download_hls.

Example:
  python scripts/hls_smoke_download.py \
    --collection HLSS30 \
    --start 2025-04-01 \
    --end 2025-04-30 \
    --bounds 114.43,-8.06,115.71,-8.85 \
    --outdir /app/data/sentinel_downloads/hlss30
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from app.services.hls_download import download_hls


def _parse_bounds(raw: str) -> list[list[float]]:
    parts = [x.strip() for x in str(raw).split(",") if x.strip()]
    if len(parts) != 4:
        raise ValueError("bounds must be: minx,miny,maxx,maxy")
    minx, miny, maxx, maxy = [float(x) for x in parts]
    return [[minx, miny], [maxx, maxy]]


def main() -> None:
    parser = argparse.ArgumentParser(description="Smoke test HLS earthaccess download path")
    parser.add_argument("--collection", default="HLSS30", help="HLSS30 | HLSL30 | ECO_L2T_STARS")
    parser.add_argument("--start", required=True, help="YYYY-MM-DD")
    parser.add_argument("--end", required=True, help="YYYY-MM-DD")
    parser.add_argument(
        "--bounds",
        required=True,
        help="minx,miny,maxx,maxy in EPSG:4326 (e.g. 114.43,-8.06,115.71,-8.85)",
    )
    parser.add_argument("--outdir", required=True, help="Output directory")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO)
    logger = logging.getLogger("hls_smoke")

    bounds = _parse_bounds(args.bounds)
    outdir = str(Path(args.outdir))

    result = download_hls(
        bounds=bounds,
        time_bounds=[args.start, args.end],
        collection=str(args.collection).upper(),
        outdir=outdir,
        logger=logger,
        existing_filenames=None,
    )

    print(
        f"done: collection={result.collection} range={result.time_bounds} "
        f"granules_found={result.granules_found} files_downloaded={result.files_downloaded} outdir={result.outdir}"
    )
    for p in (result.downloaded_files or [])[:20]:
        print(f"  - {p}")
    if len(result.downloaded_files or []) > 20:
        print(f"  ... and {len(result.downloaded_files) - 20} more")


if __name__ == "__main__":
    main()
