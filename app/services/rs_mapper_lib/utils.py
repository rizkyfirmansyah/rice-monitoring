from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Iterable, List, Optional, Sequence, Tuple

from app.services import config_store


def safe_window_intersection(a: Any, b: Any) -> Optional[Any]:
    """
    Return rasterio window intersection, or None when windows are disjoint.

    Uses manual overlap math so we never rely on rasterio's Window.intersection(),
    which raises rasterio.errors.WindowError (not ValueError) when disjoint.
    """
    from rasterio.windows import Window

    col_off = max(float(a.col_off), float(b.col_off))
    row_off = max(float(a.row_off), float(b.row_off))
    col_end = min(float(a.col_off) + float(a.width), float(b.col_off) + float(b.width))
    row_end = min(float(a.row_off) + float(a.height), float(b.row_off) + float(b.height))
    width = col_end - col_off
    height = row_end - row_off
    if width <= 0 or height <= 0:
        return None
    return Window(col_off=col_off, row_off=row_off, width=width, height=height)


def is_truthy(v: Optional[str]) -> bool:
    return str(v or "").strip().upper() in ("1", "YES", "TRUE", "ON")


def normalize_aoi_names(raw: Optional[Any]) -> Optional[List[str]]:
    """
    Coerce AOI config (string, comma-separated string, or sequence) to district names.

    Important: iterating a bare string would split into characters — callers must use this
    before filtering GeoDataFrames by AOI.
    """
    if raw is None:
        return None
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return None
        if "," in s:
            return [p.strip() for p in s.split(",") if p.strip()]
        return [s]
    if isinstance(raw, (list, tuple, set)):
        out: List[str] = []
        for item in raw:
            if item is None:
                continue
            part = str(item).strip()
            if not part:
                continue
            if "," in part:
                out.extend([p.strip() for p in part.split(",") if p.strip()])
            else:
                out.append(part)
        return out or None
    s = str(raw).strip()
    return [s] if s else None


def _norm_district_token(value: Any) -> str:
    return " ".join(str(value or "").strip().lower().split())


def aoi_bbox_wgs84_from_shapefile(
    *,
    shp_path: Path,
    aoi_names: Sequence[str],
    district_field: str = "district",
) -> Optional[Tuple[float, float, float, float]]:
    """
    Union bbox of named districts in EPSG:4326: (minx, miny, maxx, maxy).
    Same geometry as /api/districts?include_bbox when backed by the same shapefile.
    """
    if not aoi_names or not shp_path.exists():
        return None
    try:
        import geopandas as gpd
    except ImportError:
        return None
    gdf = gpd.read_file(shp_path)
    if getattr(gdf, "empty", True):
        return None
    field = district_field if district_field in gdf.columns else None
    if field is None:
        for cand in ("district", "name", "NAME", "District", "DISTRICT"):
            if cand in gdf.columns:
                field = cand
                break
    if not field:
        return None
    wanted = {_norm_district_token(n) for n in aoi_names if str(n).strip()}
    series = gdf[field].dropna().astype(str)
    mask = series.map(lambda v: _norm_district_token(v) in wanted)
    sub = gdf.loc[mask]
    if getattr(sub, "empty", True):
        return None
    if getattr(sub, "crs", None) is not None:
        try:
            sub = sub.to_crs(epsg=4326)
        except Exception:
            pass
    tb = [float(x) for x in sub.total_bounds.tolist()]
    if len(tb) != 4:
        return None
    minx, miny, maxx, maxy = tb
    return (minx, miny, maxx, maxy)


def normalize_workdir(workdir: str) -> str:
    """
    Normalize UI-friendly workdir values to container-absolute paths.
    """
    w = str(workdir or "").strip()
    if not w:
        return "/app/data"
    if w in ("data", "./data"):
        return "/app/data"
    if Path(w).is_absolute():
        return w
    return str((Path("/app") / w).resolve())


def ensure_opencl_disabled_if_needed() -> None:
    """
    Best-effort OpenCL disable for CPU runs.
    NOTE: This does not guarantee that third-party libs won't try OpenCL, but helps in most cases.
    """
    os.environ.setdefault("OPENCV_OPENCL_RUNTIME", "disabled")
    os.environ.setdefault("OPENCV_OPENCL_DEVICE", "disabled")
    enable_gpu = config_store.get_bool("ENABLE_GPU", False)
    if not enable_gpu:
        os.environ["CPL_OPENCL"] = "NO"
        os.environ.setdefault("OPENCL_DEVICE", "OFF")
        os.environ.setdefault("OPENCL_DRIVER", "OFF")
        os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")


def iter_date_doy_dirs(root: Path, year: int) -> List[Path]:
    """
    Return sorted list of directories matching <year><doy> (YYYYDDD).
    """
    if not root.exists():
        return []
    out: List[Path] = []
    for p in root.glob(f"{year}???"):
        if p.is_dir():
            out.append(p)
    return sorted(out, key=lambda x: x.name)


def ensure_dirs(paths: Iterable[Path]) -> None:
    for p in paths:
        p.mkdir(parents=True, exist_ok=True)


def stage_hls_tiles_from_downloads(
    *,
    workdir: str,
    hls_year_dir: Path,
    logger: Optional[object] = None,
) -> dict:
    """
    Stage Step-1 HLS downloads into the directory structure expected by the mosaicker:

      - Inputs expected by mosaicker:
          <workdir>/S30/<YYYYDDD>/*.tif
          <workdir>/L30/<YYYYDDD>/*.tif

      - Step-1 download layout:
          <sentinel_downloads>/hls/<YYYY>/*.tif  (flat)

    We create symlinks when possible; fall back to copy if symlinks are not supported.
    """
    w = normalize_workdir(workdir)
    src = Path(hls_year_dir)
    if not src.exists():
        return {"ok": True, "staged": 0, "skipped": 0, "src": str(src), "note": "source_missing"}

    staged = 0
    skipped = 0
    errors: List[str] = []

    # HLS filename example:
    #   HLS.S30.T50LKR.2024027T021941.v2.0.B12.tif
    # parts[1] = S30, parts[3] starts with YYYYDDD
    for f in src.glob("HLS.*.tif"):
        name = f.name
        parts = name.split(".")
        if len(parts) < 4:
            continue
        sensor = parts[1].upper().strip()
        if sensor not in ("S30", "L30"):
            continue
        dt = parts[3]
        m = re.match(r"^(\d{7})", dt)
        if not m:
            continue
        yyyyddd = m.group(1)

        dest_dir = Path(w) / sensor / yyyyddd
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / name
        if dest.exists():
            skipped += 1
            continue

        try:
            # Prefer symlink (fast, minimal space)
            dest.symlink_to(f)
            staged += 1
        except Exception:
            # Fall back to copy
            try:
                import shutil

                shutil.copy2(f, dest)
                staged += 1
            except Exception as e:
                errors.append(f"{name}: {e}")

    if logger and hasattr(logger, "info"):
        try:
            logger.info(
                f"[rs_mapper_lib] staged HLS tiles: src={src} -> workdir={w} (staged={staged}, skipped={skipped}, errors={len(errors)})"
            )
        except Exception:
            pass

    return {"ok": len(errors) == 0, "staged": staged, "skipped": skipped, "errors": errors[:10], "src": str(src), "workdir": w}


def _block_size_for_dim(dim: int, target: int = 256) -> int:
    """
    Compute a GDAL-friendly tile/block size:
    - never exceeds raster dimension
    - multiple of 16 (common requirement)
    - minimum 16 (caller should disable tiling if dim < 16)
    """
    d = int(dim)
    if d < 16:
        return d
    # Start from the largest multiple of 16 <= dim
    m16 = max(16, (d // 16) * 16)
    return min(int(target), int(m16))


def sanitize_rasterio_profile_for_write(profile: dict, *, context: str = "") -> dict:
    """
    Guard against invalid rasterio/GDAL write profiles:
    - width/height must be > 0
    - if tiled=True, block sizes must not exceed dimensions (and should be multiples of 16)
    """
    p = dict(profile or {})
    # Normalize width/height to ints (some profiles may contain numpy types)
    try:
        w = int(p.get("width") or 0)
    except Exception:
        w = 0
    try:
        h = int(p.get("height") or 0)
    except Exception:
        h = 0
    if w <= 0 or h <= 0:
        # Include a compact profile snapshot for easier debugging
        bx = p.get("blockxsize")
        by = p.get("blockysize")
        prof_snip = f"width={p.get('width')},height={p.get('height')},blockx={bx},blocky={by}"
        raise ValueError(
            f"Invalid dataset dimensions for write: {w} x {h} ({prof_snip})" + (f" ({context})" if context else "")
        )

    if bool(p.get("tiled")):
        bx = int(p.get("blockxsize") or 256)
        by = int(p.get("blockysize") or 256)
        bx2 = _block_size_for_dim(w, bx)
        by2 = _block_size_for_dim(h, by)
        # If dimensions are too small, disable tiling entirely.
        if bx2 < 16 or by2 < 16:
            p["tiled"] = False
            p.pop("blockxsize", None)
            p.pop("blockysize", None)
        else:
            p["blockxsize"] = bx2
            p["blockysize"] = by2
    return p


