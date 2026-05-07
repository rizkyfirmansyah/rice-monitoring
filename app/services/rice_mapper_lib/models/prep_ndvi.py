"""
NDVI stack regrid for inference (equivalent to main_ndvi.py --inference).

- Reproject multi-band NDVI to Bali 10 m template.
- Write ndvi/bali_ndvi_utm32750_on_template.tif.
- Mask by AOI and write ndvi/{AOI_SLUG}_ndvi.parquet (row, col, pixel_id, ndvi_b01, ...).
"""

from __future__ import annotations

import gc
import logging
import re
import warnings
from datetime import date, timedelta
from calendar import month_abbr
from pathlib import Path
from typing import Any, Dict, List, Optional

import geopandas as gpd
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import rasterio
from rasterio.features import rasterize
from rasterio.windows import Window

from .paths import RiceMapperPaths
from .prep_common import (
    read_template_profile,
    reproject_multiband_to_template,
    reproject_to_template,
    write_multiband_tif,
)

std_logger = logging.getLogger(__name__)
from app.services import config_store


NDVI_TIF_KEY = "BALI_NDVI_TIF"
DATA_YEAR_KEY = "DATA_YEAR"
SUBPROV_SHP_KEY = "BALI_SUBPROV_SHP"
SUBPROV_FIELD_KEY = "BALI_SUBPROV_FIELD"
AOI_NAMES_KEY = "BALI_AOI_NAMES"
NDVI_TRAIN_PARQUET_KEY = "BALI_NDVI_TRAIN_PARQUET"
INFERENCE_EXPORT_CHUNK_ROWS_KEY = "INFERENCE_EXPORT_CHUNK_ROWS"
PREP_TEMPORAL_ROW_CHUNK_KEY = "PREP_TEMPORAL_ROW_CHUNK"


def reproject_ndvi_stack_to_template(
    src_path: Path,
    template_path: Path,
    *,
    logger: Optional[Any] = None,
    dtype: str = "float32",
) -> tuple:
    """
    Reproject multi-band NDVI raster to match the Bali 10 m template grid.
    Returns:
        ndvi_stack: (bands, H, W) array on template grid
        out_profile: profile for writing
    """
    log = logger or std_logger
    stack, out_profile = reproject_multiband_to_template(src_path, template_path, dtype=dtype)
    nbands = int(stack.shape[0])
    for b in range(1, nbands + 1):
        log.info(f"[rice_mapper_lib] prep_ndvi: reprojected NDVI band {b}/{nbands}")
    return stack, out_profile


def ensure_same_grid(srcA: rasterio.DatasetReader, srcB: rasterio.DatasetReader) -> None:
    assert srcA.crs == srcB.crs, "CRS mismatch"
    assert srcA.transform == srcB.transform, "Transform mismatch"
    assert srcA.width == srcB.width and srcA.height == srcB.height, "Size mismatch"


def encode_pixel_uid(src_id_arr: np.ndarray, rows_arr: np.ndarray, cols_arr: np.ndarray) -> np.ndarray:
    """Pack (src_id,row,col) into int64."""
    return (
        (src_id_arr.astype("int64") << 42)
        | (rows_arr.astype("int64") << 21)
        | (cols_arr.astype("int64"))
    )


def build_training_data(
    ndvi_stack: np.ndarray,
    nbands: int,
    *,
    paths: RiceMapperPaths,
    tpl_path: Path,
    train_parquet: Optional[str] = None,
    aoi_files: Optional[List[Dict[str, Any]]] = None,
    logger: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    TRAINING parquet: sample NDVI at labeled AOI pixels.

    Mirrors reference main_ndvi.py build_training_data.
    """
    log = logger or std_logger
    train_parquet_path = (
        Path(train_parquet)
        if train_parquet
        else Path(config_store.get_str(NDVI_TRAIN_PARQUET_KEY, str(paths.ndvi_dir / "training_ndvi.parquet")))
    )
    files = aoi_files or [
        {"path": str(paths.data_dir / "1st_season_10m.tif"), "class_band": 1, "name": "1st"},
        {"path": str(paths.data_dir / "2nd_season_10m.tif"), "class_band": 1, "name": "2nd"},
    ]

    all_frames: List[pd.DataFrame] = []
    for src_id, aoi in enumerate(files, start=1):
        aoi_path = Path(str(aoi["path"]))
        class_band = int(aoi.get("class_band", 1))
        if not aoi_path.exists():
            log.warning(f"[rice_mapper_lib] prep_ndvi: missing training AOI file, skipping: {aoi_path}")
            continue

        with rasterio.open(aoi_path) as aoi_src, rasterio.open(tpl_path) as tmpl_src:
            ensure_same_grid(aoi_src, tmpl_src)

            cls = aoi_src.read(class_band, masked=True)
            labeled = (~cls.mask) & np.isin(cls.filled(np.nan), [0, 1])
            rows, cols = np.where(labeled)
            if rows.size == 0:
                log.warning(f"[rice_mapper_lib] prep_ndvi: no labeled pixels in {aoi_path.name}; skipping")
                continue

            W_aoi = aoi_src.width
            pixel_id = rows.astype("int64") * W_aoi + cols.astype("int64")
            ndvi_samples = ndvi_stack[:, rows, cols].T

            df = pd.DataFrame({
                "src_id": np.int16(src_id),
                "aoi_name": aoi_path.name,
                "row": rows.astype("int32"),
                "col": cols.astype("int32"),
                "pixel_id": pixel_id,
                "pixel_uid": encode_pixel_uid(np.int16(src_id), rows.astype("int32"), cols.astype("int32")),
                "class": cls.data[rows, cols].astype("int8"),
            })
            for b in range(nbands):
                df[f"ndvi_b{b + 1:02d}"] = ndvi_samples[:, b].astype("float32")

            all_frames.append(df)
            log.info(f"[rice_mapper_lib] prep_ndvi: AOI {aoi.get('name', aoi_path.name)} added {len(df)} samples")

    if not all_frames:
        raise ValueError("No AOI samples found for NDVI training.")

    train_df = pd.concat(all_frames, ignore_index=True)
    train_parquet_path.parent.mkdir(parents=True, exist_ok=True)
    train_df.to_parquet(train_parquet_path, index=False)
    log.info(f"[rice_mapper_lib] prep_ndvi: wrote training parquet {train_parquet_path} rows={len(train_df)}")
    return {"train_parquet": str(train_parquet_path), "rows": len(train_df)}


def build_inference_data(
    ndvi_stack: np.ndarray,
    nbands: int,
    tmpl_profile: Dict[str, Any],
    *,
    paths: RiceMapperPaths,
    tpl_path: Path,
    shp_path: Path,
    subprov_field: str,
    aoi_names: List[str],
    write_inference_tif: bool = True,
    logger: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    INFERENCE export: NDVI bands for chosen sub-provinces (mirrors reference build_inference_data).

    Masks ndvi_stack by AOI polygons, writes inference GeoTIFF and parquet with
    row, col, pixel_id, subprov_id, subprov, ndvi_b01, ndvi_b02, ...

    Returns:
        Dict with keys: ndvi_parquet, ndvi_tif (if written), nrows.
    """
    log = logger or std_logger

    with rasterio.open(tpl_path) as tmpl:
        tpl_crs = tmpl.crs
        H_t, W_t = tmpl.height, tmpl.width
        transform = tmpl.transform

    subprov = gpd.read_file(shp_path)
    subprov_sel = subprov[subprov[subprov_field].isin(aoi_names)]
    if subprov_sel.empty:
        raise ValueError(f"No sub-province in {aoi_names} found in {shp_path}.")
    subprov_sel = subprov_sel.to_crs(tpl_crs)

    unique_names = list(dict.fromkeys(subprov_sel[subprov_field].tolist()))
    name_to_id = {n: i + 1 for i, n in enumerate(unique_names)}
    id_to_name = {v: k for k, v in name_to_id.items()}

    shapes = [
        (geom, name_to_id[name])
        for geom, name in zip(subprov_sel.geometry, subprov_sel[subprov_field])
    ]
    subprov_id = rasterize(
        shapes,
        out_shape=(H_t, W_t),
        transform=transform,
        fill=0,
        dtype="uint16",
        all_touched=False,
    )
    valid = subprov_id > 0

    infer_tif = paths.ndvi_dir / f"{paths.aoi_slug}_ndvi.tif"
    if write_inference_tif:
        tif_profile = tmpl_profile.copy()
        tif_profile.update(
            count=nbands,
            dtype="float32",
            compress="DEFLATE",
        )
        infer_tif.parent.mkdir(parents=True, exist_ok=True)
        with rasterio.open(infer_tif, "w", **tif_profile) as dst:
            for b in range(nbands):
                band = ndvi_stack[b].astype("float32", copy=True)
                band[~valid] = np.nan
                dst.write(band, b + 1)
        log.info(f"[rice_mapper_lib] prep_ndvi: wrote inference NDVI GeoTIFF: {infer_tif}")

    infer_parquet = paths.ndvi_inference_parquet
    r, c = np.where(valid)
    infer_parquet.parent.mkdir(parents=True, exist_ok=True)
    chunk_rows = max(1, int(config_store.get_int(INFERENCE_EXPORT_CHUNK_ROWS_KEY, 200000) or 200000))
    total_rows = int(r.size)
    writer: Optional[pq.ParquetWriter] = None
    try:
        for start in range(0, total_rows, chunk_rows):
            end = min(start + chunk_rows, total_rows)
            rr = r[start:end]
            cc = c[start:end]
            ids = subprov_id[rr, cc].astype("uint16", copy=False)
            subprov_names = np.array([id_to_name.get(int(v), "") for v in ids], dtype=object)

            chunk_dict: Dict[str, Any] = {
                "row": rr.astype("int32", copy=False),
                "col": cc.astype("int32", copy=False),
                "pixel_id": rr.astype("int64", copy=False) * int(W_t) + cc.astype("int64", copy=False),
                "subprov_id": ids,
                "subprov": subprov_names,
            }
            for b in range(nbands):
                chunk_dict[f"ndvi_b{b + 1:02d}"] = ndvi_stack[b, rr, cc].astype("float32", copy=False)

            table = pa.Table.from_pydict(chunk_dict)
            if writer is None:
                writer = pq.ParquetWriter(str(infer_parquet), table.schema)
            writer.write_table(table)
        if writer is None:
            writer = pq.ParquetWriter(
                str(infer_parquet),
                pa.schema(
                    [
                        pa.field("row", pa.int32()),
                        pa.field("col", pa.int32()),
                        pa.field("pixel_id", pa.int64()),
                        pa.field("subprov_id", pa.uint16()),
                        pa.field("subprov", pa.string()),
                    ]
                    + [pa.field(f"ndvi_b{b + 1:02d}", pa.float32()) for b in range(nbands)]
                ),
            )
        log.info(
            f"[rice_mapper_lib] prep_ndvi: wrote inference parquet: {infer_parquet} "
            f"rows: {total_rows} chunk_rows: {chunk_rows}"
        )
    finally:
        if writer is not None:
            writer.close()

    return {
        "ndvi_parquet": str(infer_parquet),
        "ndvi_tif": str(infer_tif) if write_inference_tif else None,
        "nrows": total_rows,
    }


def write_temporal_summary_rasters(
    *,
    paths: RiceMapperPaths,
    aoi_slug: str,
    stack: np.ndarray,
    profile: Dict[str, Any],
    logger: Optional[Any] = None,
) -> Dict[str, str]:
    """
    Write deterministic AOI temporal composites from NDVI stack bands.
    - median across valid bands
    - min/max across valid bands
    - amplitude = max - min
    """
    log = logger or std_logger
    nodata = float(profile.get("nodata", np.nan))
    prof = profile.copy()
    prof.update(count=1, dtype="float32", nodata=nodata, compress="DEFLATE")

    nb, H, W = int(stack.shape[0]), int(stack.shape[1]), int(stack.shape[2])
    prof.setdefault("height", H)
    prof.setdefault("width", W)
    chunk_rows = max(64, int(config_store.get_int(PREP_TEMPORAL_ROW_CHUNK_KEY, 384) or 384))
    log.info(
        f"[rice_mapper_lib] prep_ndvi: temporal composites row_chunk={chunk_rows} grid={H}x{W} bands={nb}"
    )

    out_median = paths.ndvi_dir / f"{aoi_slug}_ndvi_temporal_median.tif"
    out_min = paths.ndvi_dir / f"{aoi_slug}_ndvi_temporal_min.tif"
    out_max = paths.ndvi_dir / f"{aoi_slug}_ndvi_temporal_max.tif"
    out_amp = paths.ndvi_dir / f"{aoi_slug}_ndvi_temporal_amp.tif"

    for p in (out_median, out_min, out_max, out_amp):
        p.parent.mkdir(parents=True, exist_ok=True)

    with (
        rasterio.open(out_median, "w", **prof) as dst_med,
        rasterio.open(out_min, "w", **prof) as dst_mn,
        rasterio.open(out_max, "w", **prof) as dst_mx,
        rasterio.open(out_amp, "w", **prof) as dst_amp,
    ):
        for hs in range(0, H, chunk_rows):
            he = min(hs + chunk_rows, H)
            sub = stack[:, hs:he, :]
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", category=RuntimeWarning)
                stripe_med = np.nanmedian(sub, axis=0).astype("float32", copy=False)
                stripe_mn = np.nanmin(sub, axis=0).astype("float32", copy=False)
                stripe_mx = np.nanmax(sub, axis=0).astype("float32", copy=False)
            stripe_amp = (stripe_mx - stripe_mn).astype("float32", copy=False)
            nv = ~np.isfinite(stripe_med)
            stripe_med = np.asarray(stripe_med, dtype="float32", order="C")
            stripe_mn = np.asarray(stripe_mn, dtype="float32", order="C")
            stripe_mx = np.asarray(stripe_mx, dtype="float32", order="C")
            stripe_amp = np.asarray(stripe_amp, dtype="float32", order="C")
            stripe_med[nv] = nodata
            stripe_mn[nv] = nodata
            stripe_mx[nv] = nodata
            stripe_amp[nv] = nodata

            win = Window(col_off=0, row_off=hs, width=W, height=he - hs)
            dst_med.write(stripe_med, 1, window=win)
            dst_mn.write(stripe_mn, 1, window=win)
            dst_mx.write(stripe_mx, 1, window=win)
            dst_amp.write(stripe_amp, 1, window=win)

    for out_path in (out_median, out_min, out_max, out_amp):
        log.info(f"[rice_mapper_lib] prep_ndvi: wrote temporal composite {out_path}")

    return {
        "median": str(out_median),
        "min": str(out_min),
        "max": str(out_max),
        "amp": str(out_amp),
    }


def write_window_composites_from_merged(
    *,
    paths: RiceMapperPaths,
    year: int,
    frequency_days: int,
    tpl_path: Path,
    shp_path: Path,
    subprov_field: str,
    aoi_names: List[str],
    index_name: str = "NDVI",
    logger: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Write AOI single-band composites per temporal window, named like:
      <AOI>_ndvi_temporal_{median|min|max|amp}_{MonYY}_{XXXd}.tif

    Sources are Step-2 merge outputs:
      merged_<INDEX>_<YEAR>_doyXXX.tif          (median)
      merged_<INDEX>_<YEAR>_doyXXX_{min|max|amp}.tif
    """
    log = logger or std_logger
    idx_u = str(index_name).upper()
    idx_l = str(index_name).lower()
    base = Path(config_store.get_str("VALID_VALUES_DATA_DIR", str(paths.base / "mosaic_imageries")))
    merged_dir = base / f"{int(frequency_days)}day" / f"{int(year)}"
    med_files = sorted(list(merged_dir.glob(f"merged_{idx_u}_{int(year)}_doy[0-9][0-9][0-9].tif")))
    if not med_files:
        log.warning(f"[rice_mapper_lib] prep_{idx_l}: no merged window rasters found under {merged_dir}")
        return {"ok": False, "reason": f"missing_merged:{merged_dir}"}

    subprov = gpd.read_file(shp_path)
    subprov_sel = subprov[subprov[subprov_field].isin(aoi_names)]
    if subprov_sel.empty:
        raise ValueError(f"No sub-province in {aoi_names} found in {shp_path}.")
    with rasterio.open(tpl_path) as tmpl:
        tpl_crs = tmpl.crs
        H_t, W_t = tmpl.height, tmpl.width
        transform = tmpl.transform
        tpl_profile = tmpl.profile.copy()
    subprov_sel = subprov_sel.to_crs(tpl_crs)
    shapes = [(geom, 1) for geom in subprov_sel.geometry if geom is not None and not geom.is_empty]
    mask = rasterize(shapes, out_shape=(H_t, W_t), transform=transform, fill=0, dtype="uint8")
    nodata_raw = tpl_profile.get("nodata", np.nan)
    nodata = np.nan if nodata_raw is None else float(nodata_raw)
    out_profile = tpl_profile.copy()
    out_profile.update(count=1, dtype="float32", nodata=nodata, compress="DEFLATE", tiled=True)

    written: List[str] = []
    for med_path in med_files:
        stem = med_path.stem
        m = re.search(r"doy(\d{3})$", stem)
        if not m:
            continue
        doy = int(m.group(1))
        dt = date(int(year), 1, 1) + timedelta(days=int(doy))
        monyy = f"{month_abbr[int(dt.month)]}{str(dt.year)[2:]}"

        src_map = {
            "median": med_path,
            "min": Path(str(med_path).replace(".tif", "_min.tif")),
            "max": Path(str(med_path).replace(".tif", "_max.tif")),
            "amp": Path(str(med_path).replace(".tif", "_amp.tif")),
        }
        for stat, src in src_map.items():
            if not src.exists():
                log.warning(f"[rice_mapper_lib] prep_{idx_l}: missing merged stat raster: {src}")
                continue
            arr, _ = reproject_to_template(src, tpl_path, dtype="float32")
            arr = arr.astype("float32", copy=False)
            arr[mask == 0] = np.nan

            out_path = paths.ndvi_dir / f"{paths.aoi_slug}_{idx_l}_temporal_{stat}_{monyy}_{int(frequency_days)}d.tif"
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with rasterio.open(out_path, "w", **out_profile) as dst:
                dst.write(arr, 1)
            written.append(str(out_path))
    return {"ok": True, "written": len(written), "outputs": written, "merged_dir": str(merged_dir)}


def run_ndvi_prep_inference(
    *,
    paths: RiceMapperPaths,
    ndvi_tif: Optional[str] = None,
    template_tif: Optional[str] = None,
    subprov_shp: Optional[str] = None,
    subprov_field: Optional[str] = None,
    aoi_names: Optional[List[str]] = None,
    data_year: Optional[int] = None,
    frequency_days: Optional[int] = None,
    write_inference_tif: bool = True,
    logger: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Run NDVI stack regrid for inference (equivalent to main_ndvi.py --inference).

    Args:
        frequency_days: Composite cadence (days) for window composites. When provided,
            this overrides the VALID_VALUES_FREQUENCY env fallback so the cadence
            stays consistent with the resolved step config from service.py
            (merge_year / count_valid / create_valid_values_cog).

    Returns:
        Dict with keys: ndvi_template_tif, ndvi_parquet, ndvi_tif (if written), aoi_slug, nbands.
    """
    log = logger or std_logger
    paths.ensure_dirs()
    year = data_year or config_store.get_int(DATA_YEAR_KEY, 2024)

    ndvi_path = Path(ndvi_tif) if ndvi_tif else Path(
        config_store.get_str(NDVI_TIF_KEY, str(paths.ndvi_dir / f"valid_values_NDVI_{year}_COG.tif"))
    )
    tpl_path = Path(template_tif) if template_tif else paths.template_tif
    shp_path = Path(subprov_shp) if subprov_shp else Path(
        config_store.get_str(SUBPROV_SHP_KEY, str(paths.boundaries_dir / "administrative" / "district.shp"))
    )
    field = subprov_field or config_store.get_str(SUBPROV_FIELD_KEY, "district")
    names = aoi_names or [x.strip() for x in config_store.get_str(AOI_NAMES_KEY, paths.aoi_slug).split(",") if x.strip()]
    if not names:
        names = [paths.aoi_slug]

    if not ndvi_path.exists():
        raise FileNotFoundError(f"NDVI raster not found: {ndvi_path}")
    if not tpl_path.exists():
        raise FileNotFoundError(f"Template raster not found: {tpl_path}")
    if not shp_path.exists():
        raise FileNotFoundError(f"Sub-province shapefile not found: {shp_path}")

    log.info(f"[rice_mapper_lib] prep_ndvi: AOI={names}, template={tpl_path}")

    stack, tmpl_profile = reproject_ndvi_stack_to_template(
        ndvi_path,
        tpl_path,
        logger=log,
        dtype="float32",
    )
    nbands, H, W = stack.shape
    log.info(f"[rice_mapper_lib] prep_ndvi: stack shape {stack.shape}")

    template_tif_path = paths.ndvi_template_tif
    write_multiband_tif(template_tif_path, stack, tmpl_profile, band_prefix="NDVI_", start_idx=1)
    log.info(f"[rice_mapper_lib] prep_ndvi: wrote {template_tif_path}")

    # 4) INFERENCE export: NDVI bands for chosen sub-provinces (same as reference build_inference_data)
    infer_result = build_inference_data(
        stack,
        nbands,
        tmpl_profile,
        paths=paths,
        tpl_path=tpl_path,
        shp_path=shp_path,
        subprov_field=field,
        aoi_names=names,
        write_inference_tif=write_inference_tif,
        logger=log,
    )

    infer_parquet = paths.ndvi_inference_parquet
    infer_tif = paths.ndvi_dir / f"{paths.aoi_slug}_ndvi.tif"
    composite_days = (
        int(frequency_days)
        if frequency_days is not None
        else int(config_store.get_int("VALID_VALUES_FREQUENCY", 30))
    )
    temporal = write_temporal_summary_rasters(
        paths=paths,
        aoi_slug=paths.aoi_slug,
        stack=stack,
        profile=tmpl_profile,
        logger=log,
    )
    del stack
    gc.collect()
    window_outputs = write_window_composites_from_merged(
        paths=paths,
        year=int(year),
        frequency_days=int(composite_days),
        tpl_path=tpl_path,
        shp_path=shp_path,
        subprov_field=field,
        aoi_names=names,
        index_name="NDVI",
        logger=log,
    )

    return {
        "ndvi_template_tif": str(template_tif_path),
        "ndvi_parquet": str(infer_parquet),
        "ndvi_tif": str(infer_tif) if write_inference_tif else None,
        "ndvi_temporal_median_tif": temporal["median"],
        "ndvi_temporal_min_tif": temporal["min"],
        "ndvi_temporal_max_tif": temporal["max"],
        "ndvi_temporal_amp_tif": temporal["amp"],
        "temporal_composite_days": composite_days,
        "ndvi_window_composites": window_outputs,
        "aoi_slug": paths.aoi_slug,
        "nbands": nbands,
    }
