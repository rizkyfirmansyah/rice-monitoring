from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np
import rasterio
import rasterio.warp
from rasterio.enums import Resampling

from .utils import normalize_workdir
from .utils import sanitize_rasterio_profile_for_write


@dataclass(frozen=True)
class IndicesConfig:
    workdir: str = "/app/data"
    year: int = 2024
    compress: str = "lzw"


def _safe_div(n: np.ndarray, d: np.ndarray) -> np.ndarray:
    out = np.full(n.shape, np.nan, dtype="float32")
    with np.errstate(divide="ignore", invalid="ignore"):
        m = d != 0
        out[m] = (n[m] / d[m]).astype("float32")
    return out


class IndicesService:
    """
    Implementation of NDVI/LSWI generation via python library instead of gdal_calc shell script
    """

    def __init__(self, *, logger: Optional[Any] = None):
        self.logger = logger

    def compute_ndvi(self, *, cfg: IndicesConfig) -> Dict[str, Any]:
        workdir = normalize_workdir(cfg.workdir)
        year = int(cfg.year)
        written = 0

        # S30: NIR=B08, RED=B04
        for nir in Path(workdir, "S30", str(year)).rglob("*B08.tif"):
            red = Path(str(nir).replace("B08", "B04"))
            out = Path(str(nir).replace("B08", "NDVI"))
            if out.exists():
                continue
            if not red.exists():
                continue
            written += 1
            self._write_index(out, nir, red, cfg.compress, mode="ndvi")

        # L30: NIR=B05, RED=B04
        for nir in Path(workdir, "L30", str(year)).rglob("*B05.tif"):
            red = Path(str(nir).replace("B05", "B04"))
            out = Path(str(nir).replace("B05", "NDVI"))
            if out.exists():
                continue
            if not red.exists():
                continue
            written += 1
            self._write_index(out, nir, red, cfg.compress, mode="ndvi")

        return {"index": "NDVI", "year": year, "written": written}

    def compute_lswi(self, *, cfg: IndicesConfig) -> Dict[str, Any]:
        workdir = normalize_workdir(cfg.workdir)
        year = int(cfg.year)
        written = 0

        # S30: NIR=B08, SWIR=B11
        for nir in Path(workdir, "S30", str(year)).rglob("*B08.tif"):
            swir = Path(str(nir).replace("B08", "B11"))
            out = Path(str(nir).replace("B08", "LSWI"))
            if out.exists():
                continue
            if not swir.exists():
                continue
            written += 1
            self._write_index(out, nir, swir, cfg.compress, mode="lswi")

        # L30: NIR=B05, SWIR=B06
        for nir in Path(workdir, "L30", str(year)).rglob("*B05.tif"):
            swir = Path(str(nir).replace("B05", "B06"))
            out = Path(str(nir).replace("B05", "LSWI"))
            if out.exists():
                continue
            if not swir.exists():
                continue
            written += 1
            self._write_index(out, nir, swir, cfg.compress, mode="lswi")

        return {"index": "LSWI", "year": year, "written": written}

    def _write_index(self, out: Path, a_path: Path, b_path: Path, compress: str, mode: str) -> None:
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(out) + ".part")
        if tmp.exists():
            try:
                tmp.unlink()
            except Exception:
                pass

        with rasterio.open(a_path) as a, rasterio.open(b_path) as b:
            if int(a.width) <= 0 or int(a.height) <= 0:
                raise RuntimeError(f"Invalid raster dimensions: {a_path} -> {a.width}x{a.height}")
            if int(b.width) <= 0 or int(b.height) <= 0:
                raise RuntimeError(f"Invalid raster dimensions: {b_path} -> {b.width}x{b.height}")

            A = a.read(1).astype("float32")
            B = b.read(1).astype("float32")

            # When mosaic produces different extents per band (e.g. different tiles passed QA),
            # reproject B to A's grid so arithmetic works
            if A.shape != B.shape or a.crs != b.crs or a.transform != b.transform:
                if self.logger:
                    self.logger.debug(
                        f"indices: aligning {b_path.name} ({B.shape}) to {a_path.name} ({A.shape}) for {mode}"
                    )
                B_dst = np.full(A.shape, np.nan, dtype="float32")
                src_nodata = b.nodata if b.nodata is not None else np.nan
                rasterio.warp.reproject(
                    source=B,
                    destination=B_dst,
                    src_transform=b.transform,
                    src_crs=b.crs,
                    dst_transform=a.transform,
                    dst_crs=a.crs,
                    resampling=Resampling.nearest,
                    src_nodata=src_nodata,
                    dst_nodata=np.nan,
                )
                B = B_dst

            idx = _safe_div(A - B, A + B)
            profile = a.profile.copy()
            profile.update(dtype="float32", count=1, compress=compress, nodata=np.nan)
            profile = sanitize_rasterio_profile_for_write(profile, context=f"indices {mode} {out.name}")
            with rasterio.open(tmp, "w", **profile) as dst:
                dst.write(idx.astype("float32"), 1)
        os.replace(tmp, out)



