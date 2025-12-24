"""HLS downloader utilities (no sentinel_toolkit dependency).

This module provides a minimal HLS fetch implementation using NASA's earthaccess
library, authenticated via ~/.netrc (mounted in Docker as /root/.netrc).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


@dataclass(frozen=True)
class HLSDownloadResult:
    outdir: str
    collection: str
    time_bounds: Tuple[str, str]
    bbox: Tuple[float, float, float, float]
    granules_found: int
    files_downloaded: int
    downloaded_files: List[str]


def _parse_bbox(bounds: Any) -> Tuple[float, float, float, float]:
    """
    bounds is expected as [[minx, miny], [maxx, maxy]].
    Returns (west, south, east, north).
    """
    if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
        raise ValueError(f"BOUNDS must be [[minx,miny],[maxx,maxy]], got: {bounds!r}")
    p1, p2 = bounds
    if not (isinstance(p1, (list, tuple)) and isinstance(p2, (list, tuple)) and len(p1) == 2 and len(p2) == 2):
        raise ValueError(f"BOUNDS must be [[minx,miny],[maxx,maxy]], got: {bounds!r}")
    minx, miny = float(p1[0]), float(p1[1])
    maxx, maxy = float(p2[0]), float(p2[1])
    west, east = (minx, maxx) if minx <= maxx else (maxx, minx)
    south, north = (miny, maxy) if miny <= maxy else (maxy, miny)
    return west, south, east, north


def _parse_time_bounds(time_bounds: Any) -> Tuple[str, str]:
    """
    Accepts ["YYYY-MM-DD ...", "YYYY-MM-DD ..."] and returns ("YYYY-MM-DD", "YYYY-MM-DD").
    """
    if not isinstance(time_bounds, (list, tuple)) or len(time_bounds) != 2:
        raise ValueError(f"TIME_BOUNDS must be a list of two date/time strings, got: {time_bounds!r}")
    start_raw, end_raw = str(time_bounds[0]), str(time_bounds[1])

    def to_date(s: str) -> str:
        # Support "YYYY-MM-DD" or "YYYY-MM-DD HH:MM:SS"
        for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                return datetime.strptime(s, fmt).date().isoformat()
            except ValueError:
                continue
        # Last resort: take first 10 chars if they look like a date
        if len(s) >= 10:
            return s[:10]
        raise ValueError(f"Unrecognized TIME_BOUNDS date format: {s!r}")

    start_date = to_date(start_raw)
    end_date = to_date(end_raw)
    return start_date, end_date


def download_hls(
    *,
    bounds: Any,
    time_bounds: Any,
    collection: str,
    outdir: str,
    logger: Optional[Any] = None,
) -> HLSDownloadResult:
    """
    Download HLS granules for a bounding box and date range.

    Args:
        bounds: [[minx,miny],[maxx,maxy]]
        time_bounds: [start, end] where start/end are parseable datetimes/strings
        collection: "HLSS30" / "HLSL30" / "ECO_L2T_STARS" (passed to earthaccess as short_name)
        outdir: output directory for downloaded files
        logger: optional logger supporting .info/.warning/.error
    """
    try:
        import earthaccess  # type: ignore
    except Exception as e:
        raise RuntimeError(
            "earthaccess is required for HLS downloads but is not installed in this environment"
        ) from e

    bbox = _parse_bbox(bounds)
    start_date, end_date = _parse_time_bounds(time_bounds)
    out_path = Path(outdir)
    out_path.mkdir(parents=True, exist_ok=True)

    if logger:
        logger.info(f"HLS download: collection={collection} bbox={bbox} dates=({start_date},{end_date}) outdir={outdir}")

    # Non-interactive auth via ~/.netrc
    auth = earthaccess.login(strategy="netrc", persist=False)
    if auth is None:
        raise RuntimeError("earthaccess login failed (netrc). Ensure /root/.netrc is mounted with NASA Earthdata creds.")

    # Search granules
    granules = earthaccess.search_data(
        short_name=collection,
        temporal=(start_date, end_date),
        bounding_box=bbox,
    )
    granules_list = list(granules) if not isinstance(granules, list) else granules
    if logger:
        logger.info(f"HLS search returned {len(granules_list)} granules")

    if not granules_list:
        return HLSDownloadResult(
            outdir=str(out_path),
            collection=collection,
            time_bounds=(start_date, end_date),
            bbox=bbox,
            granules_found=0,
            files_downloaded=0,
            downloaded_files=[],
        )

    # Download
    downloaded: Sequence[str] = earthaccess.download(granules_list, str(out_path))
    downloaded_files = [str(p) for p in downloaded] if downloaded else []

    if logger:
        logger.info(f"HLS downloaded {len(downloaded_files)} files into {outdir}")

    return HLSDownloadResult(
        outdir=str(out_path),
        collection=collection,
        time_bounds=(start_date, end_date),
        bbox=bbox,
        granules_found=len(granules_list),
        files_downloaded=len(downloaded_files),
        downloaded_files=downloaded_files,
    )


