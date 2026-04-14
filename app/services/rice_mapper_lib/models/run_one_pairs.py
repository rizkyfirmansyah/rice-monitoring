"""
run_one_pairs.py logic as a reusable module for rice_mapper_lib.

Reference behavior mirrors wri-rice-mapper run_one_pairs.py:
- Read one row from pairs_index_<AOI>.csv by index.
- Rasterize selected AOI(s) on template.
- Sample VV/VH pixels for that pair.
- Write Parquet dataset partitioned by date_str.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import geopandas as gpd
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import rasterio
from rasterio.features import rasterize
from scipy.ndimage import binary_erosion

from .paths import RiceMapperPaths
from app.services import config_store

std_logger = logging.getLogger(__name__)


def _slug(v) -> str:
    parts = v if isinstance(v, (list, tuple, set)) else [v]
    clean = [str(x).strip().replace(" ", "") for x in parts]
    return "-".join(clean)


def ensure_same_grid(srcA, srcB) -> None:
    assert srcA.crs == srcB.crs, "CRS mismatch"
    assert srcA.transform == srcB.transform, "Grid transform mismatch"
    assert srcA.width == srcB.width and srcA.height == srcB.height, "Dimensions mismatch"


def rasterize_subprovince_to_template(
    *,
    template_path: Path,
    shp_path: Path,
    field: str,
    values: List[str],
    erode_pixels: int = 1,
) -> tuple:
    """Rasterize one or more sub-provinces onto the template grid."""
    with rasterio.open(template_path) as src:
        crs = src.crs
        transform = src.transform
        H, W = src.height, src.width

    gdf = gpd.read_file(shp_path)
    if field not in gdf.columns:
        raise KeyError(f"{field} not found in {shp_path}. Fields: {list(gdf.columns)}")

    wanted = {str(v).lower() for v in values}
    sel = gdf[gdf[field].astype(str).str.lower().isin(wanted)]
    if sel.empty:
        raise ValueError(f"No feature where {field} matches {values!r}")

    sel = sel.to_crs(crs)
    mask = rasterize(
        [(geom, 1) for geom in sel.geometry],
        out_shape=(H, W),
        transform=transform,
        fill=0,
        dtype="uint8",
    )

    if erode_pixels > 0:
        for _ in range(erode_pixels):
            mask = binary_erosion(
                mask.astype(bool),
                structure=np.ones((3, 3)),
                border_value=0,
            ).astype("uint8")
    return mask, crs, transform, H, W


def sample_singleband(path: Path, rows: np.ndarray, cols: np.ndarray) -> tuple:
    """Sample a single raster band at given row/col indices."""
    with rasterio.open(path) as src:
        arr = src.read(1, masked=True).astype("float32")
        vals = arr[rows, cols]
        vals = vals.filled(np.nan).astype("float32")
        return vals, src


def _normalize_pair_key(name: str) -> str:
    base = os.path.basename(str(name))
    key_re = re.compile(r"^(?P<stem>.*?)(?:_VV|_VH)?\.tif$", re.IGNORECASE)
    m = key_re.match(base)
    return m.group("stem") if m else os.path.splitext(base)[0]


@dataclass(frozen=True)
class RunOnePairsConfig:
    paths: RiceMapperPaths
    pair_index: int
    aoi_names: Optional[List[str]] = None
    template_tif: Optional[str] = None
    subprov_shp: Optional[str] = None
    subprov_field: str = "district"
    pairs_csv: Optional[str] = None
    out_dataset_dir: Optional[str] = None
    include_diff: bool = True
    erode_pixels: int = 1
    zero_is_na: bool = True
    default_nodata_float: float = -9999.0


def run_one_pairs(*, cfg: RunOnePairsConfig, logger: Optional[Any] = None) -> Dict[str, Any]:
    """
    For one pair index from pairs_index_<AOI>.csv, extract AOI pixels and append into parquet dataset.

    Output:
      results/s1_pixels_<AOI_SLUG>_ds/date_str=YYYY-MM-DD/*.parquet
    """
    log = logger or std_logger
    paths = cfg.paths
    paths.ensure_dirs()

    # Keep heavy libs at 1 thread per task (same intent as reference script)
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    os.environ.setdefault("MKL_NUM_THREADS", "1")
    os.environ.setdefault("NUMEXPR_NUM_THREADS", "1")
    os.environ.setdefault("GDAL_NUM_THREADS", "1")
    os.environ.setdefault("GDAL_CACHEMAX", "256")

    aoi_names = cfg.aoi_names or [
        s.strip()
        for s in config_store.get_str("BALI_AOI_NAMES", ",".join(paths.aoi_names or ["Tabanan"])).split(",")
        if s.strip()
    ]
    aoi_slug = _slug(aoi_names)

    template_tif = Path(cfg.template_tif) if cfg.template_tif else paths.template_tif
    subprov_shp = (
        Path(cfg.subprov_shp)
        if cfg.subprov_shp
        else Path(config_store.get_str("BALI_SUBPROV_SHP", str(paths.boundaries_dir / "administrative" / "district.shp")))
    )
    subprov_field = cfg.subprov_field or config_store.get_str("BALI_SUBPROV_FIELD", "district")

    if cfg.pairs_csv:
        pairs_csv = Path(cfg.pairs_csv)
    else:
        env_pairs = config_store.get_str("BALI_PAIRS_CSV", "")
        if env_pairs.strip():
            pairs_csv = Path(env_pairs)
        else:
            pairs_csv = paths.results_dir / f"pairs_index_{aoi_slug}.csv"
            if not pairs_csv.exists():
                legacy_pairs = paths.results_dir / "pairs_index.csv"
                if legacy_pairs.exists():
                    pairs_csv = legacy_pairs
    out_dataset_dir = (
        Path(cfg.out_dataset_dir)
        if cfg.out_dataset_dir
        else Path(config_store.get_str("BALI_PIXELS_DATASET", str(paths.results_dir / f"s1_pixels_{aoi_slug}_ds")))
    )

    if not template_tif.exists():
        raise FileNotFoundError(f"Template tif not found: {template_tif}")
    if not subprov_shp.exists():
        raise FileNotFoundError(f"Sub-province shp not found: {subprov_shp}")
    if not pairs_csv.exists():
        raise FileNotFoundError(f"Pairs CSV not found: {pairs_csv}")

    out_dataset_dir.mkdir(parents=True, exist_ok=True)

    pairs = pd.read_csv(pairs_csv)
    if cfg.pair_index < 0 or cfg.pair_index >= len(pairs):
        raise IndexError(f"pair_index out of range: {cfg.pair_index} (len={len(pairs)})")

    row = pairs.iloc[int(cfg.pair_index)]
    key = row["pair_key"]
    date = pd.to_datetime(row["date"]) if not pd.isna(row["date"]) else pd.NaT
    vv_path = Path(str(row["vv_path"]))
    vh_path = Path(str(row["vh_path"]))

    mask, tmpl_crs, tmpl_transform, H, W = rasterize_subprovince_to_template(
        template_path=template_tif,
        shp_path=subprov_shp,
        field=subprov_field,
        values=aoi_names,
        erode_pixels=int(cfg.erode_pixels),
    )
    rr, cc = np.where(mask == 1)
    if rr.size == 0:
        raise RuntimeError(f"Selected sub-provinces {aoi_names} have no coverage on template grid.")

    pixel_id = (rr * W + cc).astype("int64")

    vv_vals, vv_src = sample_singleband(vv_path, rr, cc)
    vh_vals, vh_src = sample_singleband(vh_path, rr, cc)
    ensure_same_grid(vv_src, vh_src)
    assert vv_src.crs == tmpl_crs, "VV CRS != template CRS"
    assert vv_src.transform == tmpl_transform, "VV transform != template"
    assert vv_src.width == W and vv_src.height == H, "VV dims != template"

    if cfg.zero_is_na:
        vv_vals[np.isclose(vv_vals, 0.0)] = np.nan
        vh_vals[np.isclose(vh_vals, 0.0)] = np.nan

    rec: Dict[str, Any] = {
        "subprov_name": aoi_slug,
        "row": rr.astype("int32"),
        "col": cc.astype("int32"),
        "pixel_id": pixel_id,
        "date": date if not pd.isna(date) else pd.NaT,
        "date_str": pd.Timestamp(date).strftime("%Y-%m-%d") if not pd.isna(date) else "no_date",
        "VV": vv_vals.astype("float32"),
        "VH": vh_vals.astype("float32"),
        "pair_key": key,
        "direction": "descending",
    }
    if cfg.include_diff:
        rec["VV_minus_VH"] = (vv_vals - vh_vals).astype("float32")

    df = pd.DataFrame(rec)
    table = pa.Table.from_pandas(df, preserve_index=False)
    pq.write_to_dataset(table, root_path=str(out_dataset_dir), partition_cols=["date_str"])

    log.info(
        f"[rice_mapper_lib] run_one_pairs: {key} rows={len(df)} date={rec['date_str']} direction=descending AOI={aoi_slug}"
    )
    log.info(f"[rice_mapper_lib] run_one_pairs: dataset root: {out_dataset_dir}")

    return {
        "pair_key": str(key),
        "rows": int(len(df)),
        "date_str": str(rec["date_str"]),
        "dataset_root": str(out_dataset_dir),
    }


def run_pairs_from_index_csv(
    *,
    paths: RiceMapperPaths,
    aoi_names: Optional[List[str]] = None,
    pairs_csv: Optional[str] = None,
    skip_if_exists: bool = True,
    logger: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Equivalent to run_pairs.sh:
      for idx in tail -n +2 pairs_index_<AOI>.csv | cut -d, -f1; do run_one_pairs --index idx; done
    """
    log = logger or std_logger
    if pairs_csv:
        p_csv = Path(pairs_csv)
    else:
        env_pairs = config_store.get_str("BALI_PAIRS_CSV", "")
        if env_pairs.strip():
            p_csv = Path(env_pairs)
        else:
            names = aoi_names or [str(s).strip() for s in (paths.aoi_names or ["Tabanan"]) if str(s).strip()]
            aoi_slug = _slug(names)
            p_csv = paths.results_dir / f"pairs_index_{aoi_slug}.csv"
            if not p_csv.exists():
                legacy_pairs = paths.results_dir / "pairs_index.csv"
                if legacy_pairs.exists():
                    p_csv = legacy_pairs
    if not p_csv.exists():
        raise FileNotFoundError(f"Pairs CSV not found: {p_csv}")

    names = aoi_names or [str(s).strip() for s in (paths.aoi_names or ["Tabanan"]) if str(s).strip()]
    aoi_slug = _slug(names)
    out_dataset_dir = Path(config_store.get_str("BALI_PIXELS_DATASET", str(paths.results_dir / f"s1_pixels_{aoi_slug}_ds")))
    if bool(skip_if_exists) and out_dataset_dir.exists():
        try:
            has_any = any(out_dataset_dir.rglob("*.parquet"))
        except Exception:
            has_any = False
        if has_any:
            dataset_ok = True
            dataset_error = None
            try:
                import pyarrow.dataset as pas_ds

                dset = pas_ds.dataset(str(out_dataset_dir), format="parquet")
                if "pixel_id" not in set(dset.schema.names or []):
                    dataset_ok = False
                    dataset_error = "missing pixel_id column"
                else:
                    # Validate all parquet footers to catch corrupt shards early.
                    for fp in sorted(out_dataset_dir.rglob("*.parquet")):
                        pq.read_metadata(str(fp))
            except Exception as e:
                dataset_ok = False
                dataset_error = str(e)

            if dataset_ok:
                log.info(
                    f"[rice_mapper_lib] run_pairs: existing dataset found at {out_dataset_dir}; "
                    "skipping rerun (skip_if_exists=true)."
                )
                return {"pairs_csv": str(p_csv), "processed": 0, "results": [], "dataset_root": str(out_dataset_dir), "skipped": True}

            log.warning(
                f"[rice_mapper_lib] run_pairs: existing dataset at {out_dataset_dir} is unreadable/corrupt "
                f"({dataset_error}); rebuilding from pairs."
            )
            try:
                shutil.rmtree(out_dataset_dir)
            except Exception as e:
                log.warning(f"[rice_mapper_lib] run_pairs: failed to clean corrupt dataset dir {out_dataset_dir}: {e}")
            out_dataset_dir.mkdir(parents=True, exist_ok=True)

    pairs = pd.read_csv(p_csv)
    if pairs.empty:
        return {"pairs_csv": str(p_csv), "processed": 0, "results": []}

    # Guard against stale pairs_index.csv rows pointing to deleted/moved files.
    if {"vv_path", "vh_path"}.issubset(set(pairs.columns)):
        vv_exists = pairs["vv_path"].astype(str).map(lambda p: Path(p).exists())
        vh_exists = pairs["vh_path"].astype(str).map(lambda p: Path(p).exists())
        valid_mask = vv_exists & vh_exists
        dropped = int((~valid_mask).sum())
        if dropped > 0:
            log.warning(
                f"[rice_mapper_lib] run_pairs: dropping {dropped} stale pair rows with missing VV/VH paths."
            )
            pairs = pairs.loc[valid_mask].copy()
        if pairs.empty:
            raise FileNotFoundError(
                f"All rows in pairs CSV are stale/missing files: {p_csv}. "
                "Re-run prepare_pairs to rebuild pairs_index.csv."
            )

    if "index" in pairs.columns:
        indices = [int(x) for x in pairs["index"].tolist()]
    else:
        indices = list(range(len(pairs)))

    results: List[Dict[str, Any]] = []
    for idx in indices:
        out = run_one_pairs(
            cfg=RunOnePairsConfig(
                paths=paths,
                pair_index=int(idx),
                aoi_names=names,
                pairs_csv=str(p_csv),
                erode_pixels=int(config_store.get_int("BALI_ERODE_PIXELS", 1)),
                zero_is_na=bool(config_store.get_bool("BALI_ZERO_IS_NA", True)),
            ),
            logger=log,
        )
        results.append(out)

    return {"pairs_csv": str(p_csv), "processed": len(results), "results": results}

