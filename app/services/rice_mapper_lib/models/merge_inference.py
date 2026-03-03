from __future__ import annotations

import glob
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import numpy as np
import pandas as pd
import rasterio
from rasterio.enums import ColorInterp

from .paths import RiceMapperPaths


NODATA = 255
PALETTE = {
    0: (160, 160, 160, 255),  # non-rice: grey
    1: (34, 139, 34, 255),  # rice: green
    255: (0, 0, 0, 0),  # nodata: transparent
}


def merge_inference_shards_to_tifs(
    *,
    paths: RiceMapperPaths,
    variant_tag: str = "xgb",
    infer_dir: Optional[str] = None,
    template_tif: Optional[str] = None,
    out_dir: Optional[str] = None,
    logger: Optional[Any] = None,
) -> Dict[str, str]:
    """
    Merge per-slice inference shards into:
      - <AOI>_class_<variant>.tif
      - <AOI>_prob_<variant>.tif
    """
    paths.ensure_dirs()
    aoi_name = paths.aoi_slug

    infer_dir_p = Path(infer_dir) if infer_dir else (paths.results_dir / f"{aoi_name}_infer_shards")
    template_tif_p = Path(template_tif) if template_tif else (paths.boundaries_dir / "bali_10m_template.tif")
    out_dir_p = Path(out_dir) if out_dir else (paths.results_dir / "inference")
    out_dir_p.mkdir(parents=True, exist_ok=True)

    out_class = out_dir_p / f"{aoi_name}_class_{variant_tag}.tif"
    out_prob = out_dir_p / f"{aoi_name}_prob_{variant_tag}.tif"

    if not template_tif_p.exists():
        raise FileNotFoundError(f"Template tif not found: {template_tif_p}")

    with rasterio.open(str(template_tif_p)) as src:
        profile = src.profile.copy()
        H, W = src.height, src.width

    cls = np.full((H, W), NODATA, dtype=np.uint8)
    prob_arr = np.full((H, W), np.nan, dtype=np.float32)

    pattern = str(infer_dir_p / f"infer_slice_*_{variant_tag}.parquet")
    files = sorted(glob.glob(pattern))
    if not files:
        raise FileNotFoundError(f"No prediction shards found in {infer_dir_p}. Pattern used: {pattern}")

    if logger:
        logger.info(f"[rice_mapper_lib] merge: Found {len(files)} shards in {infer_dir_p}")

    for fp in files:
        df = pd.read_parquet(fp, engine="pyarrow")
        if df.empty:
            continue
        if not {"row", "col", "pred"}.issubset(df.columns):
            raise KeyError(f"{fp} is missing required columns row/col/pred")
        r = df["row"].to_numpy(dtype=np.int64)
        c = df["col"].to_numpy(dtype=np.int64)
        p = df["pred"].to_numpy(dtype=np.uint8)
        m = (r >= 0) & (r < H) & (c >= 0) & (c < W)
        if not np.any(m):
            continue
        cls[r[m], c[m]] = p[m]
        if "prob" in df.columns:
            prob_arr[r[m], c[m]] = df["prob"].to_numpy(dtype=np.float32)[m]

    # classification tiff
    prof_cls = profile.copy()
    prof_cls.update(
        driver="GTiff",
        dtype="uint8",
        count=1,
        compress="LZW",
        nodata=NODATA,
        BIGTIFF="IF_SAFER",
        tiled=True,
        blockxsize=256,
        blockysize=256,
    )
    with rasterio.open(str(out_class), "w", **prof_cls) as dst:
        dst.write(cls, 1)
        dst.colorinterp = (ColorInterp.palette,)
        dst.write_colormap(1, PALETTE)

    # probability tiff
    prof_p = profile.copy()
    prof_p.update(
        driver="GTiff",
        dtype="float32",
        count=1,
        compress="LZW",
        nodata=np.nan,
        BIGTIFF="IF_SAFER",
        tiled=True,
        blockxsize=256,
        blockysize=256,
    )
    with rasterio.open(str(out_prob), "w", **prof_p) as dst:
        dst.write(prob_arr, 1)

    if logger:
        logger.info(f"[rice_mapper_lib] merge: wrote {out_class} and {out_prob}")

    return {"class_tif": str(out_class), "prob_tif": str(out_prob)}


def merge_inference_to_tif(
    *,
    paths: RiceMapperPaths,
    variant_tag: str = "xgb",
    infer_dir: Optional[str] = None,
    template_tif: Optional[str] = None,
    out_dir: Optional[str] = None,
    logger: Optional[Any] = None,
) -> Dict[str, str]:
    """
    Reference-style alias for merge_inference_to_tif.py behavior.

    Keeps naming aligned with the legacy script step:
      submit_merge_inference_to_tif.sh -> merge_inference_to_tif.py
    """
    return merge_inference_shards_to_tifs(
        paths=paths,
        variant_tag=variant_tag,
        infer_dir=infer_dir,
        template_tif=template_tif,
        out_dir=out_dir,
        logger=logger,
    )






