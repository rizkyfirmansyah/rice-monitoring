"""Validate Sentinel-1 GeoTIFF readability before COG conversion or warp."""
from __future__ import annotations

import math
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional, Sequence, Tuple

import rasterio
from rasterio.windows import Window


def resolve_s1_vv_vh_bands(
    descriptions: Optional[Sequence[Optional[str]]] = None,
    *,
    legacy_default: bool = False,
) -> Tuple[int, int]:
    """
    Return (vv_band_index, vh_band_index) as 1-based GDAL/rasterio band numbers.

  Modern SNAP Step-1 exports label band 1=VV and band 2=VH. Older stacks used the
  opposite order; when descriptions are missing, ``legacy_default=True`` keeps
  band 1=VH / band 2=VV for backward compatibility.
    """
    desc1 = (descriptions[0] or "").strip().lower() if descriptions and len(descriptions) >= 1 else ""
    desc2 = (descriptions[1] or "").strip().lower() if descriptions and len(descriptions) >= 2 else ""
    if "vv" in desc1 and "vh" in desc2:
        return 1, 2
    if "vh" in desc1 and "vv" in desc2:
        return 2, 1
    if legacy_default:
        return 2, 1
    return 1, 2


def repair_snap_s1_geotiff(src_path: Path, dst_path: Path) -> Tuple[bool, str]:
    """
    Rewrite a SNAP GeoTIFF with clean TIFF tags.

    Fixes GDAL warp/COG failures caused by Photometric/ExtraSamples tag mismatches
    while preserving georeferencing and pixel values.
    """
    cmd = [
        "gdal_translate",
        "-of",
        "GTiff",
        "-ot",
        "Float32",
        "-co",
        "COMPRESS=DEFLATE",
        "-co",
        "TILED=YES",
        "-co",
        "BLOCKXSIZE=256",
        "-co",
        "BLOCKYSIZE=256",
        "-co",
        "PHOTOMETRIC=MINISBLACK",
        "-co",
        "INTERLEAVE=BAND",
        "-co",
        "BIGTIFF=IF_SAFER",
        str(src_path),
        str(dst_path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except Exception as e:
        return False, str(e)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "gdal_translate failed").strip()
        return False, err[:800]
    if not dst_path.exists() or dst_path.stat().st_size <= 0:
        return False, "repair produced empty output"
    return True, ""


def validate_s1_geotiff_readable(path: Path, *, min_bands: int = 2) -> Tuple[bool, str]:
    """
    Return (ok, reason). Performs lightweight metadata checks plus sampled reads
    to catch truncated/corrupt internal TIFF tiles (TIFFFillTile / IReadBlock errors).
    """
    p = Path(path)
    if not p.exists():
        return False, "file not found"
    try:
        size = p.stat().st_size
        if size <= 0:
            return False, "empty file"
    except OSError as e:
        return False, f"stat failed: {e}"

    try:
        with rasterio.open(p) as src:
            if src.width <= 0 or src.height <= 0:
                return False, f"invalid dimensions {src.width}x{src.height}"
            if src.crs is None:
                return False, "missing CRS"
            if int(src.count) < int(min_bands):
                return False, f"expected >={min_bands} bands, found {src.count}"

            tf = src.transform
            for name, v in (("a", tf.a), ("e", tf.e)):
                if not math.isfinite(float(v)):
                    return False, f"non-finite geotransform {name}={v!r}"
            if abs(float(tf.a)) < 1e-12 and abs(float(tf.e)) < 1e-12:
                return False, "degenerate geotransform"

            _sample_read_bands(src, bands=range(1, min(int(src.count), min_bands) + 1))
    except Exception as e:
        return False, str(e)
    return True, ""


def _sample_read_bands(src: Any, *, bands: range) -> None:
    """Read scattered windows to surface corrupt tile strips early."""
    h, w = int(src.height), int(src.width)
    wh, ww = min(512, h), min(512, w)
    y_points = sorted({0, max(0, h // 4), max(0, h // 2), max(0, (3 * h) // 4), max(0, h - wh)})
    x_points = sorted({0, max(0, w // 4), max(0, w // 2), max(0, (3 * w) // 4), max(0, w - ww)})
    seen: set[tuple[int, int]] = set()
    for y in y_points:
        for x in x_points:
            key = (int(x), int(y))
            if key in seen:
                continue
            seen.add(key)
            win = Window(x, y, min(ww, w - x), min(wh, h - y))
            for b in bands:
                arr = src.read(int(b), window=win)
                if arr.size == 0:
                    raise RuntimeError(f"empty read band={b} window={win}")


def gdal_can_decode_entire_geotiff(path: Path) -> Tuple[bool, str]:
    """
    Force GDAL to decode every pixel (stronger than gdalinfo metadata-only checks).
    """
    with tempfile.TemporaryDirectory(prefix="s1_gdal_probe_") as td:
        out = Path(td) / "probe.tif"
        cmd = f"gdal_translate -of GTiff -co COMPRESS=NONE {shlex.quote(str(path))} {shlex.quote(str(out))}"
        proc = subprocess.run(shlex.split(cmd), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "gdal_translate probe failed").strip()
            return False, err[:800]
    return True, ""


def repair_snap_s1_geotiff_inplace(path: Path) -> Tuple[bool, str]:
    """Repair SNAP GeoTIFF quirks in place (atomic replace)."""
    p = Path(path)
    with tempfile.TemporaryDirectory(prefix="s1_repair_") as td:
        tmp = Path(td) / f"{p.stem}_repaired.tif"
        ok, err = repair_snap_s1_geotiff(p, tmp)
        if not ok:
            return False, err
        shutil.move(str(tmp), str(p))
    return True, ""


def filter_readable_s1_tifs(
    paths: list[Path],
    *,
    logger: Optional[Any] = None,
    context: str = "s1",
) -> Tuple[list[Path], list[Tuple[Path, str]]]:
    """Partition inputs into readable vs rejected paths."""
    ok_list: list[Path] = []
    bad: list[Tuple[Path, str]] = []
    for p in paths:
        readable, reason = validate_s1_geotiff_readable(p)
        if readable:
            ok_list.append(p)
        else:
            bad.append((p, reason))
            if logger:
                logger.warning(
                    f"[rs_mapper_lib] {context}: skipping unreadable S1 GeoTIFF "
                    f"{p.name}: {reason}"
                )
    return ok_list, bad
