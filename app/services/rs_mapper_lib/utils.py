from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterable, List, Optional


def is_truthy(v: Optional[str]) -> bool:
    return str(v or "").strip().upper() in ("1", "YES", "TRUE", "ON")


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
    enable_gpu = is_truthy(os.environ.get("ENABLE_GPU"))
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


