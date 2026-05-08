from __future__ import annotations

import gc
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import geopandas as gpd
import joblib
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.dataset as ds
import rasterio
import rasterio.mask as rio_mask
from scipy.signal import savgol_filter
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, f1_score, recall_score
from sklearn.model_selection import train_test_split
from xgboost import XGBClassifier

from .paths import RiceMapperPaths
from .prep_dem import run_dem_prep_inference
from .prep_ndvi import run_ndvi_prep_inference
from .prep_lswi import run_lswi_prep_inference
from app.services import config_store

std_logger = logging.getLogger(__name__)


def _clean_cat(s: str) -> str:
    s = str(s).strip()
    s = "".join(ch if ch.isalnum() else "_" for ch in s)
    return s.strip("_")


def _alias_unknown_direction_to_descending(df: pd.DataFrame, log: Any) -> pd.DataFrame:
    """
    build_s1_training uses direction='unknown' when job summary CSVs are missing.
    Inference run_pairs uses 'descending'. Treat unknown/blank as descending for training.
    """
    if df.empty or "direction" not in df.columns:
        return df
    s = df["direction"].astype(str).str.strip().str.lower()
    unk = df["direction"].isna() | s.isin(("", "unknown", "nan"))
    if not unk.any():
        return df
    if log:
        log.info(
            f"[rice_mapper_lib] train_xgb: treating {int(unk.sum())} rows with unknown/blank "
            "direction as 'descending' for filter/sample"
        )
    out = df.copy()
    out.loc[unk, "direction"] = "descending"
    return out


def _load_parquet(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"Parquet input not found: {path}")
    try:
        return pd.read_parquet(path)
    except Exception:
        dset = ds.dataset(str(path), format="parquet")
        return dset.to_table().to_pandas()


def _load_s1_training_parquet(
    path: Path,
    row_limit: Optional[int],
    log: Any,
    *,
    keep_only_direction: Optional[str] = None,
) -> pd.DataFrame:
    """
    Load S1 pixel parquet or hive dataset. When row_limit is set, scan only enough
    rows to reach the cap so huge datasets do not OOM the worker.
    If keep_only_direction is provided, row limiting is applied *after* that filter
    so the sample is not accidentally all ascending rows.
    """
    if not path.exists():
        raise FileNotFoundError(f"Parquet input not found: {path}")
    if log:
        log.info(
            f"[rice_mapper_lib] train_xgb: opening S1 parquet dataset path={path} "
            f"row_cap={row_limit or 'unlimited'}"
        )
    if not row_limit or row_limit <= 0:
        df = _load_parquet(path)
        df = _alias_unknown_direction_to_descending(df, log)
        if keep_only_direction and "direction" in df.columns:
            want = str(keep_only_direction).strip().lower()
            df = df[df["direction"].astype(str).str.strip().str.lower().eq(want)].copy()
        if log:
            log.info(f"[rice_mapper_lib] train_xgb: loaded full S1 rows={len(df)} from {path}")
        return df
    try:
        dset = ds.dataset(str(path), format="parquet")
        if log:
            names = list(dset.schema.names or [])
            log.info(
                f"[rice_mapper_lib] train_xgb: S1 dataset schema fields={len(names)} "
                f"sample={names[:10]}"
            )
        frames: List[pd.DataFrame] = []
        n = 0
        scanner = dset.scanner(batch_size=65536)
        for i, batch in enumerate(scanner.to_batches(), start=1):
            dfb = batch.to_pandas()
            dfb = _alias_unknown_direction_to_descending(dfb, None)
            if keep_only_direction and "direction" in dfb.columns:
                want = str(keep_only_direction).strip().lower()
                dfb = dfb[dfb["direction"].astype(str).str.strip().str.lower().eq(want)]
            if dfb.empty:
                continue
            frames.append(dfb)
            n += len(dfb)
            if log and (i % 10 == 0):
                log.info(
                    f"[rice_mapper_lib] train_xgb: S1 scan progress "
                    f"batches={i} rows={n}/{row_limit}"
                )
            if n >= row_limit:
                break
        if not frames:
            # Preserve schema columns so downstream validation errors stay accurate
            # (e.g. empty-after-direction-filter instead of missing pixel_id).
            return pd.DataFrame(columns=list(dset.schema.names or []))
        df = pd.concat(frames, ignore_index=True)
        if len(df) > row_limit:
            df = df.iloc[:row_limit].copy()
        if log:
            log.info(
                f"[rice_mapper_lib] train_xgb: S1 scan row_cap={row_limit} -> rows={len(df)} from {path}"
            )
        return df
    except Exception as e:
        if log:
            log.warning(
                f"[rice_mapper_lib] train_xgb: row-capped S1 load failed ({e}); "
                "trying full read then head() (may use large memory)."
            )
        df = _load_parquet(path)
        df = _alias_unknown_direction_to_descending(df, log)
        if keep_only_direction and "direction" in df.columns:
            want = str(keep_only_direction).strip().lower()
            df = df[df["direction"].astype(str).str.strip().str.lower().eq(want)].copy()
        return df.iloc[: min(row_limit, len(df))].copy()


def _dataset_schema_names(path: Path) -> List[str]:
    if not path.exists():
        return []
    try:
        dset = ds.dataset(str(path), format="parquet")
        return list(dset.schema.names or [])
    except Exception:
        return []


def _load_parquet_columns(path: Path, columns: Optional[List[str]] = None) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"Parquet input not found: {path}")
    try:
        dset = ds.dataset(str(path), format="parquet")
        if columns:
            keep = [c for c in columns if c in (dset.schema.names or [])]
            if keep:
                return dset.to_table(columns=keep).to_pandas()
        return dset.to_table().to_pandas()
    except Exception:
        # Fallback to pandas reader if Arrow dataset projection fails.
        if columns:
            try:
                return pd.read_parquet(path, columns=columns)
            except Exception:
                pass
        return pd.read_parquet(path)


def _load_parquet_columns_for_pixels(
    path: Path,
    columns: Optional[List[str]],
    pixel_ids: Optional[np.ndarray],
    *,
    log: Any = None,
) -> pd.DataFrame:
    """
    Load projected parquet columns filtered to active pixel IDs when possible.
    This prevents loading full inference parquet tables for NDVI/LSWI/DEM.
    """
    if not path.exists():
        raise FileNotFoundError(f"Parquet input not found: {path}")
    pix = (
        pd.Series(pixel_ids if pixel_ids is not None else [], dtype="int64")
        .dropna()
        .astype("int64")
        .unique()
    )
    if len(pix) == 0:
        return pd.DataFrame(columns=list(columns or []))
    try:
        dset = ds.dataset(str(path), format="parquet")
        names = list(dset.schema.names or [])
        keep = [c for c in (columns or names) if c in names]
        id_col = next((c for c in ("pixel_id", "grid_id", "gridid", "id") if c in names), None)
        if id_col:
            if id_col not in keep:
                keep.append(id_col)
            table = dset.to_table(
                columns=keep,
                filter=ds.field(id_col).isin([int(v) for v in pix.tolist()]),
            )
            out = table.to_pandas()
            if log:
                log.info(
                    f"[rice_mapper_lib] train_xgb: loaded {path.name} filtered rows={len(out)} "
                    f"pixels={len(pix)} id_col={id_col}"
                )
            if len(out) == 0:
                # Some upstream datasets may use a different pixel-id encoding.
                # Fall back to projected full read to preserve prior behavior.
                out = dset.to_table(columns=keep).to_pandas()
                if log:
                    log.warning(
                        f"[rice_mapper_lib] train_xgb: filtered load returned 0 rows for {path.name}; "
                        "falling back to full projected read (higher memory)."
                    )
            return out
        out = dset.to_table(columns=keep if keep else None).to_pandas()
        for c in ("pixel_id", "grid_id", "gridid", "id"):
            if c in out.columns:
                out = out[pd.to_numeric(out[c], errors="coerce").isin(pix)].copy()
                break
        if log:
            log.info(
                f"[rice_mapper_lib] train_xgb: loaded {path.name} (fallback filter) rows={len(out)} "
                f"pixels={len(pix)}"
            )
        return out
    except Exception:
        out = _load_parquet_columns(path, columns)
        for c in ("pixel_id", "grid_id", "gridid", "id"):
            if c in out.columns:
                out = out[pd.to_numeric(out[c], errors="coerce").isin(pix)].copy()
                break
        if log:
            log.info(
                f"[rice_mapper_lib] train_xgb: loaded {path.name} (pandas fallback filter) rows={len(out)} "
                f"pixels={len(pix)}"
            )
        return out


def _load_parquet_columns_for_rowcol(
    path: Path,
    columns: Optional[List[str]],
    coords: pd.DataFrame,
    *,
    log: Any = None,
) -> pd.DataFrame:
    """
    Load projected parquet columns filtered by (row, col) pairs.
    This is robust when pixel_id encoding differs across datasets.
    """
    if not path.exists():
        raise FileNotFoundError(f"Parquet input not found: {path}")
    if coords.empty or "row" not in coords.columns or "col" not in coords.columns:
        return pd.DataFrame(columns=list(columns or []))
    coord = coords[["row", "col"]].copy()
    coord["row"] = pd.to_numeric(coord["row"], errors="coerce")
    coord["col"] = pd.to_numeric(coord["col"], errors="coerce")
    coord = coord.dropna().drop_duplicates()
    if coord.empty:
        return pd.DataFrame(columns=list(columns or []))
    row_vals = coord["row"].astype("int64").unique().tolist()
    col_vals = coord["col"].astype("int64").unique().tolist()
    try:
        dset = ds.dataset(str(path), format="parquet")
        names = list(dset.schema.names or [])
        if "row" not in names or "col" not in names:
            return pd.DataFrame(columns=list(columns or []))
        keep = [c for c in (columns or names) if c in names]
        for rc in ("row", "col"):
            if rc not in keep:
                keep.append(rc)
        table = dset.to_table(
            columns=keep,
            filter=ds.field("row").isin([int(v) for v in row_vals]) & ds.field("col").isin([int(v) for v in col_vals]),
        )
        out = table.to_pandas()
    except Exception:
        out = _load_parquet_columns(path, columns)
        if not {"row", "col"}.issubset(out.columns):
            return pd.DataFrame(columns=list(columns or []))
    out["row"] = pd.to_numeric(out["row"], errors="coerce")
    out["col"] = pd.to_numeric(out["col"], errors="coerce")
    out = out.dropna(subset=["row", "col"]).copy()
    out["row"] = out["row"].astype("int64")
    out["col"] = out["col"].astype("int64")
    coord["row"] = coord["row"].astype("int64")
    coord["col"] = coord["col"].astype("int64")
    out = out.merge(coord, on=["row", "col"], how="inner")
    if log:
        log.info(
            f"[rice_mapper_lib] train_xgb: loaded {path.name} row/col-filtered rows={len(out)} "
            f"coords={len(coord)}"
        )
    return out


def _normalize_id(df: pd.DataFrame) -> str:
    for col in ("pixel_id", "grid_id", "gridid", "id"):
        if col in df.columns:
            if col != "pixel_id":
                df.rename(columns={col: "pixel_id"}, inplace=True)
            return "pixel_id"
    lower = {str(c).lower(): c for c in df.columns}
    for key in ("pixel_id", "grid_id", "gridid", "id"):
        if key in lower:
            src = lower[key]
            if src != "pixel_id":
                df.rename(columns={src: "pixel_id"}, inplace=True)
            return "pixel_id"
    raise KeyError("No pixel_id/grid_id column found in training data.")


def _joined_left_id_col(df: pd.DataFrame) -> str:
    for c in ("pixel_id", "pixel_id_left"):
        if c in df.columns:
            return c
    raise KeyError("Joined dataframe missing pixel_id/pixel_id_left.")


def _resolve_label(df: pd.DataFrame, label_col: str) -> str:
    if label_col in df.columns:
        return label_col
    for c in ("label", "rice", "is_rice", "class", "target", "y"):
        if c in df.columns:
            return c
    raise KeyError(f"Label column not found (tried {label_col!r} and common alternatives).")


def _coerce_label(series: pd.Series) -> pd.Series:
    if pd.api.types.is_numeric_dtype(series):
        return series.astype("int64")
    mapping = {
        "rice": 1,
        "nonrice": 0,
        "non-rice": 0,
        "0": 0,
        "1": 1,
        "true": 1,
        "false": 0,
        "yes": 1,
        "no": 0,
    }
    vals = series.astype(str).str.strip().str.lower()
    out = vals.map(mapping)
    if out.isna().any():
        # Try numeric cast for any remaining values
        out = pd.to_numeric(vals, errors="coerce")
    return out.fillna(0).astype("int64")


def _to_datetime_mixed(series: pd.Series, *, utc: bool = False) -> pd.Series:
    """
    Robust datetime parsing for mixed formats (date-only + timestamp strings).
    """
    try:
        return pd.to_datetime(series, utc=utc, format="mixed", errors="coerce")
    except Exception:
        return pd.to_datetime(series, utc=utc, errors="coerce")


def _q(series: pd.Series, p: float) -> float:
    return float(np.nanpercentile(series, p)) if series.notna().any() else np.nan


def _one_hot_fixed(series, prefix: str, categories: List[str]) -> pd.DataFrame:
    if categories is None or len(categories) == 0:
        return pd.DataFrame(index=series.index)
    s = pd.Categorical(series, categories=categories)
    d = pd.get_dummies(s, prefix=prefix).astype("uint8")
    wanted = [f"{prefix}_{c}" for c in categories]
    return d.reindex(columns=wanted, fill_value=0)


def _compute_min_max_range(vals: np.ndarray) -> Tuple[float, float, float]:
    vals = vals.astype("float32")
    if not np.isfinite(vals).any():
        return (np.nan, np.nan, np.nan)
    vmin = float(np.nanmin(vals))
    vmax = float(np.nanmax(vals))
    return (vmin, vmax, vmax - vmin)


def _best_sg_window(n_points: int, polyorder: int = 2, target: int = 9, min_w: int = 5) -> int:
    if n_points < (polyorder + 2):
        return 0
    candidates = [w for w in range(min_w, min(n_points, target * 2) + 1) if w % 2 == 1 and w > polyorder]
    return min(candidates, key=lambda w: abs(w - target)) if candidates else 0


def _sg_smooth_series(x: pd.Series, polyorder: int = 2, target_window: int = 9) -> pd.Series:
    vals = x.values.astype(float)
    n = len(vals)
    w = _best_sg_window(n, polyorder=polyorder, target=target_window)
    if w == 0 or n < w or np.isnan(vals).sum() > n - 3:
        return x
    sm = savgol_filter(vals, window_length=w, polyorder=polyorder, mode="interp")
    return pd.Series(sm, index=x.index)


def _resample_12d_median_anchor(g: pd.DataFrame, num_cols: List[str]) -> pd.DataFrame:
    g = g.sort_values("date").set_index("date")
    keep = [c for c in num_cols if c in g.columns]
    if not keep or g.empty:
        return pd.DataFrame()
    start = g.index.min()
    g12 = g[keep].resample("12D", origin=start).median()
    g12 = g12.rename(columns={c: f"{c}_12d" for c in keep})
    g12["date"] = g12.index
    return g12.reset_index(drop=True)


def _interpolate_with_max_gap(series: pd.Series, max_gap: pd.Timedelta) -> pd.Series:
    s = series.sort_index()
    out = s.copy()
    valid = s.dropna()
    if valid.empty:
        return out

    idx = valid.index.to_list()
    for i in range(len(idx) - 1):
        t0, t1 = idx[i], idx[i + 1]
        if (t1 - t0) > max_gap:
            continue
        rng = s.loc[t0:t1].index
        if len(rng) <= 2:
            continue
        total = (t1 - t0).total_seconds()
        if total <= 0:
            continue
        secs = (rng - t0).total_seconds()
        y0, y1 = valid.at[t0], valid.at[t1]
        y = y0 + (y1 - y0) * (secs / total)
        for ts, val in zip(rng[1:-1], y[1:-1]):
            out.at[ts] = val
    return out


def _compute_district_rice_fraction_from_rasters(
    district_gdf: gpd.GeoDataFrame,
    label_rasters: List[Dict[str, Any]],
    *,
    district_field: str,
    class_rice: int = 1,
    class_nonrice: int = 0,
    logger: Optional[Any] = None,
) -> Dict[str, float]:
    log = logger or std_logger
    frac_dict: Dict[str, float] = {}
    for _, row in district_gdf.iterrows():
        geom = [row.geometry]
        dist_name_clean = _clean_cat(row[district_field])
        rice_count = 0
        nonrice_count = 0
        for info in label_rasters:
            path = Path(str(info["path"]))
            band_index = int(info.get("class_band", 1))
            if not path.exists():
                log.warning(f"[rice_mapper_lib] train_xgb: label raster not found: {path}")
                continue
            with rasterio.open(path) as src:
                out_data, _ = rio_mask.mask(src, geom, crop=True, filled=True)
                band = out_data[band_index - 1]
                nodata = src.nodata
                valid = band != nodata if nodata is not None else np.ones_like(band, dtype=bool)
                if not np.any(valid):
                    continue
                vals = band[valid]
                rice_count += int(np.sum(vals == class_rice))
                nonrice_count += int(np.sum(vals == class_nonrice))
        denom = rice_count + nonrice_count
        frac_dict[dist_name_clean] = (rice_count / float(denom)) if denom > 0 else 0.0
    return frac_dict


@dataclass(frozen=True)
class TrainXGBConfig:
    paths: RiceMapperPaths
    s1_pixels_parquet: Optional[str] = None
    ndvi_parquet: Optional[str] = None
    lswi_parquet: Optional[str] = None
    dem_parquet: Optional[str] = None
    label_col: str = "label"
    model_out: Optional[str] = None
    max_rows: Optional[int] = None
    xgb_params: Optional[Dict[str, Any]] = None


def train_xgb_rice_model(*, cfg: TrainXGBConfig, logger: Optional[Any] = None) -> Dict[str, Any]:
    log = logger or std_logger
    paths = cfg.paths
    paths.ensure_dirs()

    def _resolve_path(raw: Optional[str], default: Path) -> Path:
        if raw and str(raw).strip() not in (".", "./"):
            return Path(raw)
        return default

    # Reference-aligned default paths
    s1_path = _resolve_path(cfg.s1_pixels_parquet, paths.data_dir / "s1_pixels_by_gridid.parquet")
    ndvi_path = _resolve_path(cfg.ndvi_parquet, paths.ndvi_dir / "training_ndvi.parquet")
    lswi_path = _resolve_path(cfg.lswi_parquet, paths.lswi_dir / "training_lswi.parquet")
    dem_path = _resolve_path(cfg.dem_parquet, paths.dem_dir / "training_elev_slope.parquet")
    if not dem_path.exists():
        # Prefer current pipeline output naming (per-AOI parquet) over legacy training filename.
        dem_candidates = [
            paths.elev_slope_inference_parquet,
            paths.dem_dir / f"{paths.aoi_slug}_elev_slope.parquet",
            paths.dem_dir / "training_elev_slope.parquet",
        ]
        dem_path = next((p for p in dem_candidates if p.exists()), dem_path)
        if not dem_path.exists():
            # Auto-generate DEM parquet from template + AOI mask (same logic used by inference prep).
            try:
                dem_build = run_dem_prep_inference(
                    paths=paths,
                    aoi_names=list(paths.aoi_names or [paths.aoi_slug]),
                    write_inference_tif=False,
                    logger=log,
                )
                built_dem = Path(str(dem_build.get("elev_slope_parquet") or ""))
                if built_dem.exists():
                    dem_path = built_dem
            except Exception as e:
                log.warning(f"[rice_mapper_lib] train_xgb: DEM auto-build failed: {e}")
    if not dem_path.exists():
        raise FileNotFoundError(
            f"Parquet input not found: {dem_path}. "
            f"Checked/attempted: {paths.elev_slope_inference_parquet}"
        )

    def _parquet_has_col(p: Path, col: str) -> bool:
        if not p.exists():
            return False
        try:
            dset = ds.dataset(str(p), format="parquet")
            names = set(dset.schema.names or [])
            if col in names:
                return True
            frags = list(dset.get_fragments())
            if frags:
                phys = frags[0].physical_schema
                return col in set(phys.names or [])
        except Exception:
            return False
        return False

    # If legacy training NDVI/LSWI parquets exist but are schema-incompatible
    # (e.g. missing `pixel_id`), prefer current inference-format parquets.
    ndvi_candidates = [ndvi_path, paths.ndvi_inference_parquet, paths.ndvi_dir / "_ndvi.parquet"]
    ndvi_path = next((p for p in ndvi_candidates if _parquet_has_col(p, "pixel_id")), ndvi_path)
    lswi_candidates = [lswi_path, paths.lswi_inference_parquet, paths.lswi_dir / "_lswi.parquet"]
    lswi_path = next((p for p in lswi_candidates if _parquet_has_col(p, "pixel_id")), lswi_path)

    # Auto-build NDVI/LSWI parquet fallback when legacy training parquet is missing.
    if not _parquet_has_col(ndvi_path, "pixel_id"):
        try:
            ndvi_build = run_ndvi_prep_inference(
                paths=paths,
                aoi_names=list(paths.aoi_names or [paths.aoi_slug]),
                write_inference_tif=True,
                logger=log,
            )
            built_ndvi = Path(str(ndvi_build.get("ndvi_parquet") or ""))
            if _parquet_has_col(built_ndvi, "pixel_id"):
                ndvi_path = built_ndvi
                log.info(f"[rice_mapper_lib] train_xgb: NDVI auto-build fallback -> {ndvi_path}")
        except Exception as e:
            log.warning(f"[rice_mapper_lib] train_xgb: NDVI auto-build fallback failed: {e}")

    if not _parquet_has_col(lswi_path, "pixel_id"):
        try:
            lswi_build = run_lswi_prep_inference(
                paths=paths,
                aoi_names=list(paths.aoi_names or [paths.aoi_slug]),
                write_inference_tif=True,
                logger=log,
            )
            built_lswi = Path(str(lswi_build.get("lswi_parquet") or ""))
            if _parquet_has_col(built_lswi, "pixel_id"):
                lswi_path = built_lswi
                log.info(f"[rice_mapper_lib] train_xgb: LSWI auto-build fallback -> {lswi_path}")
        except Exception as e:
            log.warning(f"[rice_mapper_lib] train_xgb: LSWI auto-build fallback failed: {e}")

    # Ensure DEM parquet is also compatible.
    if not _parquet_has_col(dem_path, "pixel_id"):
        dem_path = paths.elev_slope_inference_parquet
        if not dem_path.exists():
            raise FileNotFoundError(f"DEM parquet missing pixel_id column: {dem_path}")
    model_out = _resolve_path(cfg.model_out, paths.results_dir / "models_v4" / f"xgb_rice_model_{paths.aoi_slug}.joblib")
    template_tif = Path(config_store.get_str("BALI_TEMPLATE_TIF", str(paths.template_tif)))
    subprov_shp = Path(config_store.get_str("BALI_SUBPROV_SHP", str(paths.boundaries_dir / "administrative" / "district.shp")))
    subprov_field = config_store.get_str("BALI_SUBPROV_FIELD", "district")
    district_shp = Path(config_store.get_str("BALI_DISTRICT_SHP", str(paths.boundaries_dir / "administrative" / "village.shp")))
    district_field = config_store.get_str("BALI_DISTRICT_FIELD", "village")
    district_shp_ind3 = Path(config_store.get_str("BALI_DISTRICT_SHP_IND3", str(paths.boundaries_dir / "administrative" / "sub_district.shp")))
    district_field_ind3 = config_store.get_str("BALI_DISTRICT_FIELD_IND3", "subdist")
    dist_frac_json = Path(config_store.get_str("BALI_OUT_DISTRICT_FRAC_JSON", str(paths.results_dir / "district_rice_frac_IND_4.json")))
    dist_frac_json_ind3 = Path(config_store.get_str("BALI_OUT_DISTRICT_FRAC_JSON_IND3", str(paths.results_dir / "district_rice_frac_IND_3.json")))
    data_year = int(config_store.get_int("DATA_YEAR", 2024))
    expected_parquet_label_rows = int(
        config_store.get_int(
            "TRAIN_EXPECTED_PARQUET_LABEL_ROWS",
            config_store.get_int("TRAIN_EXPECTED_TOTAL_SAMPLES", 0),
        )
        or 0
    )
    core_regencies = [
        _clean_cat(s).lower().replace("_", "")
        for s in str(config_store.get_str("CORE_REGENCIES", "Tabanan,Gianyar")).split(",")
        if str(s).strip()
    ]
    model_out.parent.mkdir(parents=True, exist_ok=True)
    dist_frac_json.parent.mkdir(parents=True, exist_ok=True)
    dist_frac_json_ind3.parent.mkdir(parents=True, exist_ok=True)

    # =====================================================
    # LOAD & PREPARE SENTINEL-1
    # Policy: use descending-pass S1 only (matches inference run_pairs). Rows with
    # missing/unknown direction are coerced to descending so job-CSV gaps do not
    # empty the training set; ascending data is never mixed in.
    # =====================================================
    default_load_cap = config_store.get_int("TRAIN_MAX_ROWS", 300000) or 300000
    load_cap = config_store.get_int("TRAIN_S1_LOAD_ROW_CAP", int(default_load_cap)) or None
    log.info(
        f"[rice_mapper_lib] train_xgb: loading S1 from {s1_path} "
        f"(TRAIN_S1_LOAD_ROW_CAP={load_cap or 'unlimited'})"
    )
    df_raw = _load_s1_training_parquet(
        s1_path,
        load_cap,
        log,
        keep_only_direction="descending",
    )
    log.info(
        f"[rice_mapper_lib] train_xgb: s1 stage loaded rows={len(df_raw)} "
        f"unique_pixels={int(df_raw['pixel_id'].nunique()) if 'pixel_id' in df_raw.columns else -1}"
    )
    try:
        _normalize_id(df_raw)
    except KeyError as e:
        raise KeyError(
            f"S1 training parquet at {s1_path} has no pixel_id/grid_id/gridid/id column "
            f"(or could not be read as a Parquet dataset). Underlying error: {e}"
        ) from e
    df_raw = _alias_unknown_direction_to_descending(df_raw, log)
    if "direction" in df_raw.columns:
        before_dir = len(df_raw)
        df_raw = df_raw[df_raw["direction"].astype(str).str.lower().eq("descending")].copy()
        log.info(
            f"[rice_mapper_lib] train_xgb: s1 stage descending_filter kept={len(df_raw)} "
            f"dropped={before_dir - len(df_raw)}"
        )
    if df_raw.empty:
        raise RuntimeError(
            f"S1 training dataset is empty after descending-direction filter (path={s1_path}). "
            "Increase TRAIN_S1_LOAD_ROW_CAP or verify descending-direction records exist."
        )
    if "direction" in df_raw.columns:
        direction_counts = (
            df_raw["direction"]
            .astype(str)
            .str.strip()
            .str.lower()
            .value_counts()
            .to_dict()
        )
        log.info(
            f"[rice_mapper_lib] train_xgb: using direction distribution {direction_counts}"
        )
    if "date" not in df_raw.columns:
        raise KeyError(f"S1 parquet missing required 'date' column: {s1_path}")
    df_raw["date"] = _to_datetime_mixed(df_raw["date"], utc=True).dt.tz_convert(None)
    if {"VV", "VH"}.issubset(df_raw.columns):
        df_raw["VVVH_linear"] = 10.0 ** ((df_raw["VV"] - df_raw["VH"]) / 10.0)
    num_cols = [c for c in ["VV", "VH", "VVVH_linear"] if c in df_raw.columns]
    log.info(
        f"[rice_mapper_lib] train_xgb: S1 after filter rows={len(df_raw)} "
        f"unique_pixels={int(df_raw['pixel_id'].nunique())}"
    )

    # =====================================================
    # STEP 1/2/3: 12D median, interpolation, SG smoothing
    # =====================================================
    gb_keys = ["pixel_id"] + (["direction"] if "direction" in df_raw.columns else [])

    # Build per-group 12D series explicitly to avoid pandas reset_index collisions
    # such as: "cannot insert direction, already exists".
    resampled_frames: List[pd.DataFrame] = []
    for grp_vals, g in df_raw.groupby(gb_keys, dropna=False):
        r = _resample_12d_median_anchor(g, num_cols)
        if r.empty:
            continue
        grp_tuple = grp_vals if isinstance(grp_vals, tuple) else (grp_vals,)
        for k, v in zip(gb_keys, grp_tuple):
            r[k] = v
        resampled_frames.append(r)
    if resampled_frames:
        df_12d = pd.concat(resampled_frames, ignore_index=True)
    else:
        base_cols = gb_keys + ["date"] + [f"{c}_12d" for c in num_cols]
        df_12d = pd.DataFrame(columns=base_cols)
    meta_cols = [c for c in ["plot_uid", "grid_id_code", "class", "season", "row", "col"] if c in df_raw.columns]
    if meta_cols:
        meta = df_raw.groupby(gb_keys, as_index=False)[meta_cols].first()
        df_12d = df_12d.merge(meta, on=gb_keys, how="left")

    max_interp_gap = pd.Timedelta("48D")
    num_cols_12d = [c for c in df_12d.columns if c.endswith("_12d") and pd.api.types.is_numeric_dtype(df_12d[c])]
    interp_frames: List[pd.DataFrame] = []
    for _, block in df_12d.groupby(gb_keys, dropna=False):
        b = block.sort_values("date").set_index("date")
        for c in num_cols_12d:
            b[c] = _interpolate_with_max_gap(b[c], max_interp_gap)
        interp_frames.append(b.reset_index())
    df_12d_interp = pd.concat(interp_frames, ignore_index=True) if interp_frames else df_12d.copy()

    smooth_frames: List[pd.DataFrame] = []
    for _, block in df_12d_interp.groupby(gb_keys, dropna=False):
        b = block.sort_values("date").copy()
        for base in num_cols:
            c = f"{base}_12d"
            if c in b.columns:
                b[c.replace("_12d", "_sg")] = _sg_smooth_series(b.set_index("date")[c]).values
        smooth_frames.append(b)
    df_sg = pd.concat(smooth_frames, ignore_index=True) if smooth_frames else df_12d_interp.copy()
    log.info(f"[rice_mapper_lib] train_xgb: after 12d resample + SG smoothing rows={len(df_sg)}")
    active_pixel_ids = (
        pd.to_numeric(df_sg.get("pixel_id", pd.Series([], dtype="float64")), errors="coerce")
        .dropna()
        .astype("int64")
        .unique()
    )
    active_template_pixel_ids = active_pixel_ids
    if {"row", "col"}.issubset(df_sg.columns) and template_tif.exists():
        try:
            with rasterio.open(template_tif) as _tpl:
                tpl_w = int(_tpl.width)
            rr = pd.to_numeric(df_sg["row"], errors="coerce")
            cc = pd.to_numeric(df_sg["col"], errors="coerce")
            rc_ok = rr.notna() & cc.notna()
            if rc_ok.any():
                active_template_pixel_ids = (
                    rr[rc_ok].astype("int64") * tpl_w + cc[rc_ok].astype("int64")
                ).astype("int64").unique()
                log.info(
                    "[rice_mapper_lib] train_xgb: computed template pixel IDs from row/col "
                    f"pixels={len(active_template_pixel_ids)} template_width={tpl_w}"
                )
        except Exception as e:
            log.warning(
                f"[rice_mapper_lib] train_xgb: could not derive template pixel IDs from row/col: {e}"
            )
    log.info(
        f"[rice_mapper_lib] train_xgb: active training pixels after SG={len(active_pixel_ids)}"
    )
    # Release big intermediates from 12d pipeline before DEM/NDVI/LSWI + spatial joins.
    del resampled_frames, interp_frames, smooth_frames, df_12d, df_12d_interp, df_raw
    gc.collect()

    # =====================================================
    # DEM merge + topo categories
    # =====================================================
    dem_cols_wanted = ["pixel_id", "grid_id", "gridid", "id", "elev_cat", "slope_cat", "row", "col", "elevation", "slope_deg", "slope_pct"]
    active_coords = (
        df_sg[[c for c in ["row", "col"] if c in df_sg.columns]]
        .dropna()
        .drop_duplicates()
        .copy()
        if {"row", "col"}.issubset(df_sg.columns)
        else pd.DataFrame(columns=["row", "col"])
    )
    dem_schema = _dataset_schema_names(dem_path)
    if {"row", "col"}.issubset(set(dem_schema)):
        dem = _load_parquet_columns_for_rowcol(dem_path, dem_cols_wanted, active_coords, log=log)
    else:
        dem = _load_parquet_columns_for_pixels(
            dem_path,
            dem_cols_wanted,
            active_template_pixel_ids,
            log=log,
        )
    _normalize_id(dem)
    dem = dem.drop_duplicates("pixel_id")
    if "slope_pct" in dem.columns:
        if "slope_deg" not in dem.columns or pd.to_numeric(dem["slope_deg"], errors="coerce").max() <= 1.0:
            dem["slope_deg"] = pd.to_numeric(dem["slope_pct"], errors="coerce") * 100.0
    if "elevation" in dem.columns:
        e = pd.to_numeric(dem["elevation"], errors="coerce").astype("float64")
        dem["elev_cat"] = np.select([(e <= 500), (e <= 1000)], [1, 2], default=3).astype("float32")
    if "slope_deg" in dem.columns:
        sp = pd.to_numeric(dem["slope_deg"], errors="coerce").astype("float64")
        dem["slope_cat"] = np.select([(sp <= 5), (sp <= 15)], [1, 2], default=3).astype("float32")

    keep_dem_cols = [c for c in ["pixel_id", "elev_cat", "slope_cat", "row", "col", "elevation", "slope_deg"] if c in dem.columns]
    dem_merge_keys = ["row", "col"] if {"row", "col"}.issubset(df_sg.columns) and {"row", "col"}.issubset(dem.columns) else ["pixel_id"]
    df_sg = df_sg.merge(dem[keep_dem_cols], on=dem_merge_keys, how="left", suffixes=("", "_dem"))
    for c in ("elevation", "slope_deg", "elev_cat", "slope_cat"):
        dem_c = f"{c}_dem"
        if c in df_sg.columns and dem_c in df_sg.columns:
            df_sg[c] = df_sg[c].where(df_sg[c].notna(), df_sg[dem_c])
            df_sg.drop(columns=[dem_c], inplace=True)
    log.info(
        f"[rice_mapper_lib] train_xgb: DEM merge rows={len(df_sg)} dem_rows={len(dem)}"
    )

    # =====================================================
    # FEATURE ENGINEERING (seasonal aggregation)
    # =====================================================
    df_feat = df_sg.copy()
    df_feat["date"] = _to_datetime_mixed(df_feat["date"], utc=False)
    df_feat["month"] = df_feat["date"].dt.month

    if "season" in df_feat.columns:
        def _in_season_window(season, month):
            return (season == 1 and 1 <= month <= 7) or (season == 2 and 6 <= month <= 12)
        df_feat = df_feat[df_feat.apply(lambda r: _in_season_window(r["season"], r["month"]), axis=1)].copy()
    else:
        df_feat["season"] = 1

    grp_keys = ["pixel_id", "season"]
    agg_frames: List[pd.DataFrame] = []
    for (pid, season), g in df_feat.groupby(grp_keys, dropna=False):
        row: Dict[str, Any] = {"pixel_id": pid, "season": season}
        for col in ["VH_sg", "VV_sg", "VVVH_linear_sg"]:
            if col in g.columns:
                vals = pd.to_numeric(g[col], errors="coerce").to_numpy(dtype=float)
                row[f"{col}_max"] = np.nanmax(vals) if np.isfinite(vals).any() else np.nan
                row[f"{col}_min"] = np.nanmin(vals) if np.isfinite(vals).any() else np.nan
                row[f"{col}_std"] = np.nanstd(vals) if np.isfinite(vals).any() else np.nan
        for meta_col in ["plot_uid", "class", "row", "col"]:
            if meta_col in g.columns:
                row[meta_col] = g[meta_col].iloc[0]
        agg_frames.append(pd.DataFrame([row]))
    agg = pd.concat(agg_frames, ignore_index=True) if agg_frames else pd.DataFrame(columns=["pixel_id", "season"])
    agg_pixel_ids = (
        pd.to_numeric(agg.get("pixel_id", pd.Series([], dtype="float64")), errors="coerce")
        .dropna()
        .astype("int64")
        .unique()
    )
    agg_template_pixel_ids = agg_pixel_ids
    if {"row", "col"}.issubset(dem.columns) and template_tif.exists():
        try:
            with rasterio.open(template_tif) as _tpl:
                tpl_w = int(_tpl.width)
            dem_rc = dem[["pixel_id", "row", "col"]].dropna().drop_duplicates("pixel_id")
            if not dem_rc.empty:
                keep_pix = pd.Series(agg_pixel_ids, dtype="int64")
                dem_rc = dem_rc[dem_rc["pixel_id"].isin(keep_pix)].copy()
                if not dem_rc.empty:
                    agg_template_pixel_ids = (
                        pd.to_numeric(dem_rc["row"], errors="coerce").astype("int64") * tpl_w
                        + pd.to_numeric(dem_rc["col"], errors="coerce").astype("int64")
                    ).astype("int64").unique()
                    log.info(
                        "[rice_mapper_lib] train_xgb: mapped seasonal agg pixels to template IDs "
                        f"pixels={len(agg_template_pixel_ids)} template_width={tpl_w}"
                    )
        except Exception as e:
            log.warning(
                f"[rice_mapper_lib] train_xgb: could not map agg pixels to template IDs: {e}"
            )
    log.info(
        f"[rice_mapper_lib] train_xgb: seasonal agg rows={len(agg)} pixels={len(agg_pixel_ids)}"
    )
    del df_feat, df_sg
    gc.collect()

    # =====================================================
    # ADD NDVI + LSWI MIN/MAX/RANGE
    # =====================================================
    ndvi_schema = _dataset_schema_names(ndvi_path)
    ndvi_band_cols = sorted([c for c in ndvi_schema if c.startswith("ndvi_b")])
    ndvi_id_candidates = [c for c in ["pixel_id", "grid_id", "gridid", "id"] if c in ndvi_schema]
    agg_coords = (
        agg[[c for c in ["row", "col"] if c in agg.columns]].dropna().drop_duplicates().copy()
        if {"row", "col"}.issubset(agg.columns)
        else pd.DataFrame(columns=["row", "col"])
    )
    if {"row", "col"}.issubset(set(ndvi_schema)) and not agg_coords.empty:
        ndvi = _load_parquet_columns_for_rowcol(
            ndvi_path,
            ([c for c in ["row", "col"] + ndvi_id_candidates + ndvi_band_cols if c] if ndvi_schema else None),
            agg_coords,
            log=log,
        )
    else:
        ndvi = _load_parquet_columns_for_pixels(
            ndvi_path,
            (ndvi_id_candidates + ndvi_band_cols) if ndvi_schema else None,
            agg_template_pixel_ids,
            log=log,
        )
    _normalize_id(ndvi)
    ndvi = ndvi.drop_duplicates("pixel_id")
    ndvi_cols = [c for c in ndvi.columns if c.startswith("ndvi_b")]
    if ndvi_cols and not ndvi.empty:
        ndvi_vals = ndvi[ndvi_cols].to_numpy(dtype="float32")
        ndvi_feat = np.array([_compute_min_max_range(v) for v in ndvi_vals], dtype="float32")
        cols = [f"ndvi_{data_year}_min", f"ndvi_{data_year}_max", f"ndvi_{data_year}_range"]
        if ndvi_feat.ndim == 1:
            ndvi_feat = ndvi_feat.reshape(-1, len(cols))
        ndvi_stats = pd.DataFrame(ndvi_feat, columns=cols)
        if {"row", "col"}.issubset(ndvi.columns) and {"row", "col"}.issubset(agg.columns):
            ndvi_stats["row"] = pd.to_numeric(ndvi["row"], errors="coerce").astype("int64")
            ndvi_stats["col"] = pd.to_numeric(ndvi["col"], errors="coerce").astype("int64")
            ndvi_stats = ndvi_stats.drop_duplicates(["row", "col"])
            agg = agg.merge(ndvi_stats, on=["row", "col"], how="left")
        else:
            ndvi_stats["pixel_id"] = ndvi["pixel_id"].values
            agg = agg.merge(ndvi_stats, on="pixel_id", how="left")

    lswi_schema = _dataset_schema_names(lswi_path)
    lswi_band_cols = sorted([c for c in lswi_schema if c.startswith("lswi_b")])
    lswi_id_candidates = [c for c in ["pixel_id", "grid_id", "gridid", "id"] if c in lswi_schema]
    if {"row", "col"}.issubset(set(lswi_schema)) and not agg_coords.empty:
        lswi = _load_parquet_columns_for_rowcol(
            lswi_path,
            ([c for c in ["row", "col"] + lswi_id_candidates + lswi_band_cols if c] if lswi_schema else None),
            agg_coords,
            log=log,
        )
    else:
        lswi = _load_parquet_columns_for_pixels(
            lswi_path,
            (lswi_id_candidates + lswi_band_cols) if lswi_schema else None,
            agg_template_pixel_ids,
            log=log,
        )
    _normalize_id(lswi)
    lswi = lswi.drop_duplicates("pixel_id")
    lswi_cols = [c for c in lswi.columns if c.startswith("lswi_b")]
    if lswi_cols and not lswi.empty:
        lswi_vals = lswi[lswi_cols].to_numpy(dtype="float32")
        lswi_feat = np.array([_compute_min_max_range(v) for v in lswi_vals], dtype="float32")
        cols = [f"lswi_{data_year}_min", f"lswi_{data_year}_max", f"lswi_{data_year}_range"]
        if lswi_feat.ndim == 1:
            lswi_feat = lswi_feat.reshape(-1, len(cols))
        lswi_stats = pd.DataFrame(lswi_feat, columns=cols)
        if {"row", "col"}.issubset(lswi.columns) and {"row", "col"}.issubset(agg.columns):
            lswi_stats["row"] = pd.to_numeric(lswi["row"], errors="coerce").astype("int64")
            lswi_stats["col"] = pd.to_numeric(lswi["col"], errors="coerce").astype("int64")
            lswi_stats = lswi_stats.drop_duplicates(["row", "col"])
            agg = agg.merge(lswi_stats, on=["row", "col"], how="left")
        else:
            lswi_stats["pixel_id"] = lswi["pixel_id"].values
            agg = agg.merge(lswi_stats, on="pixel_id", how="left")

    # =====================================================
    # SUBPROVINCE + DISTRICT LOOKUP
    # =====================================================
    if not template_tif.exists():
        raise FileNotFoundError(f"Template tif not found: {template_tif}")
    with rasterio.open(template_tif) as src:
        template_crs = src.crs
        template_transform = src.transform

    pix_coords = dem[[c for c in ["pixel_id", "row", "col"] if c in dem.columns]].drop_duplicates("pixel_id").copy()
    if "row" not in pix_coords.columns or "col" not in pix_coords.columns:
        if {"pixel_id", "row", "col"}.issubset(df_raw.columns):
            pix_coords = df_raw[["pixel_id", "row", "col"]].drop_duplicates("pixel_id").copy()
        else:
            raise RuntimeError("Could not derive row/col coordinates for pixel spatial joins.")

    rows = pix_coords["row"].to_numpy()
    cols = pix_coords["col"].to_numpy()
    xs, ys = rasterio.transform.xy(template_transform, rows, cols, offset="center")
    pix_coords["x"] = xs
    pix_coords["y"] = ys

    gdf_pix = gpd.GeoDataFrame(
        pix_coords,
        geometry=gpd.points_from_xy(pix_coords["x"], pix_coords["y"]),
        crs=template_crs,
    )

    subprov = gpd.read_file(subprov_shp)
    if subprov.crs is None:
        raise RuntimeError("SUBPROV_SHP has no CRS defined.")
    subprov = subprov.to_crs(template_crs)

    gdf_join = gpd.sjoin(
        gdf_pix[["pixel_id", "geometry"]],
        subprov[[subprov_field, "geometry"]],
        how="left",
        predicate="within",
    )
    join_id_col = _joined_left_id_col(gdf_join)
    subprov_df = (
        gdf_join[[join_id_col, subprov_field]]
        .rename(columns={join_id_col: "pixel_id"})
        .rename(columns={subprov_field: "subprov_name"})
        .drop_duplicates("pixel_id")
    )
    subprov_df["subprov_name"] = subprov_df["subprov_name"].astype("string").map(_clean_cat)
    subprov_cats = sorted(subprov[subprov_field].dropna().astype(str).map(_clean_cat).unique())

    district_gdf = gpd.read_file(district_shp)
    if district_gdf.crs is None:
        raise RuntimeError("DISTRICT_SHP has no CRS defined.")
    if "NAME_1" in district_gdf.columns:
        district_gdf = district_gdf[district_gdf["NAME_1"] == "Bali"].copy()
    district_gdf = district_gdf.to_crs(template_crs)

    dist_join = gpd.sjoin(
        gdf_pix[["pixel_id", "geometry"]],
        district_gdf[[district_field, "geometry"]],
        how="left",
        predicate="within",
    )
    dist_join_id_col = _joined_left_id_col(dist_join)
    district_df = (
        dist_join[[dist_join_id_col, district_field]]
        .rename(columns={dist_join_id_col: "pixel_id"})
        .rename(columns={district_field: "district_name"})
        .drop_duplicates("pixel_id")
    )
    district_df["district_name"] = district_df["district_name"].astype("string").map(_clean_cat)

    district_df_ind3 = pd.DataFrame(columns=["pixel_id", "district_name_3"])
    district_gdf_ind3 = None
    if district_shp_ind3.exists():
        try:
            district_gdf_ind3 = gpd.read_file(district_shp_ind3)
            if district_gdf_ind3.crs is None:
                raise RuntimeError("DISTRICT_SHP_IND3 has no CRS defined.")
            if "NAME_1" in district_gdf_ind3.columns:
                district_gdf_ind3 = district_gdf_ind3[district_gdf_ind3["NAME_1"] == "Bali"].copy()
            district_gdf_ind3 = district_gdf_ind3.to_crs(template_crs)
            dist_join_ind3 = gpd.sjoin(
                gdf_pix[["pixel_id", "geometry"]],
                district_gdf_ind3[[district_field_ind3, "geometry"]],
                how="left",
                predicate="within",
            )
            dist_join_ind3_id_col = _joined_left_id_col(dist_join_ind3)
            district_df_ind3 = (
                dist_join_ind3[[dist_join_ind3_id_col, district_field_ind3]]
                .rename(columns={dist_join_ind3_id_col: "pixel_id"})
                .rename(columns={district_field_ind3: "district_name_3"})
                .drop_duplicates("pixel_id")
            )
            district_df_ind3["district_name_3"] = district_df_ind3["district_name_3"].astype("string").map(_clean_cat)
        except Exception as e:
            log.warning(f"[rice_mapper_lib] train_xgb: could not build level-3 district join: {e}")

    topo = dem.groupby("pixel_id", as_index=False)[[c for c in ["elev_cat", "slope_cat"] if c in dem.columns]].first()
    topo = topo.merge(subprov_df, on="pixel_id", how="left")
    topo = topo.merge(district_df, on="pixel_id", how="left")
    if not district_df_ind3.empty:
        topo = topo.merge(district_df_ind3, on="pixel_id", how="left")

    elev_cats = [1, 2, 3]
    slope_cats = [1, 2, 3]
    elev_dum = _one_hot_fixed(topo.get("elev_cat", np.nan), "elevcat", elev_cats)
    slope_dum = _one_hot_fixed(topo.get("slope_cat", np.nan), "slopecat", slope_cats)
    subprov_dum = _one_hot_fixed(topo.get("subprov_name", pd.Series([], dtype="string")), "subprov", subprov_cats)
    topo_cols = [c for c in ["pixel_id", "subprov_name", "district_name", "district_name_3"] if c in topo.columns]
    topo = pd.concat([topo[topo_cols], elev_dum, slope_dum, subprov_dum], axis=1)
    agg = agg.merge(topo, on="pixel_id", how="left")
    log.info(f"[rice_mapper_lib] train_xgb: feature table rows={len(agg)} (with topo/one-hot)")
    log.info(
        f"[rice_mapper_lib] train_xgb: feature stage unique_pixel_id={int(agg['pixel_id'].nunique())} "
        f"rows_per_pixel_mean={float(len(agg) / max(1, agg['pixel_id'].nunique())):.3f}"
    )

    # =====================================================
    # LABEL SOURCE (reference-aligned: parquet label column) + TRAIN/TEST SPLIT
    # =====================================================
    label_col = _resolve_label(agg, cfg.label_col)
    agg[label_col] = _coerce_label(agg[label_col])
    before_binary = len(agg)
    agg = agg[agg[label_col].isin([0, 1])].copy()
    agg = agg.dropna(subset=[label_col]).copy()
    if agg.empty:
        raise RuntimeError(
            "No binary labels available in assembled feature table. "
            "Ensure S1 training parquet includes class/label values (0/1)."
        )
    log.info(
        "[rice_mapper_lib] train_xgb: using parquet labels from assembled features "
        f"label_col={label_col} rows={len(agg)} dropped_non_binary={before_binary - len(agg)} "
        f"class_counts={agg[label_col].value_counts().to_dict()}"
    )

    if cfg.max_rows:
        agg = agg.sample(n=min(int(cfg.max_rows), len(agg)), random_state=42)

    agg = agg.reset_index(drop=True)
    # Optional sanity check for operators who set an expected parquet-labeled row count.
    # Default is disabled (0) to avoid misleading "expected 992" warnings in parquet-label mode.
    if expected_parquet_label_rows > 0 and len(agg) != expected_parquet_label_rows:
        log.warning(
            "[rice_mapper_lib] train_xgb: parquet label-row count mismatch "
            f"(TRAIN_EXPECTED_PARQUET_LABEL_ROWS={expected_parquet_label_rows}, got={len(agg)})."
        )
    unique_plots = agg["plot_uid"].dropna().unique() if "plot_uid" in agg.columns else np.array([])
    if len(unique_plots) > 1:
        train_plots, test_plots = train_test_split(unique_plots, test_size=0.2, random_state=42)
        train_df = agg[agg["plot_uid"].isin(train_plots)].reset_index(drop=True)
        test_df = agg[agg["plot_uid"].isin(test_plots)].reset_index(drop=True)
    else:
        split_test_size = 0.2 if len(agg) > 5 else 0.5
        split_stratify = agg[label_col] if agg[label_col].nunique() > 1 else None
        train_df, test_df = train_test_split(
            agg,
            test_size=split_test_size,
            random_state=42,
            stratify=split_stratify,
        )
    log.info(f"[rice_mapper_lib] train_xgb: split train={len(train_df)} test={len(test_df)}")

    # =====================================================
    # FEATURE LIST (reference-style)
    # =====================================================
    feature_cols = [
        "VV_sg_max", "VV_sg_min", "VV_sg_std",
        "VH_sg_max", "VH_sg_min", "VH_sg_std",
        "VVVH_linear_sg_max", "VVVH_linear_sg_min", "VVVH_linear_sg_std",
        f"ndvi_{data_year}_min", f"ndvi_{data_year}_max", f"ndvi_{data_year}_range",
        f"lswi_{data_year}_min", f"lswi_{data_year}_max", f"lswi_{data_year}_range",
    ] + [f"elevcat_{c}" for c in elev_cats] + [f"slopecat_{c}" for c in slope_cats] + [f"subprov_{c}" for c in subprov_cats]

    for c in feature_cols:
        if c not in train_df.columns:
            train_df[c] = np.nan
        if c not in test_df.columns:
            test_df[c] = np.nan

    X_train = train_df[feature_cols].replace([np.inf, -np.inf], np.nan)
    X_test = test_df[feature_cols].replace([np.inf, -np.inf], np.nan)
    medians = X_train.median(numeric_only=True)
    X_train = X_train.fillna(medians)
    X_test = X_test.fillna(medians)
    y_train = train_df[label_col].astype(int)
    y_test = test_df[label_col].astype(int)

    # =====================================================
    # SAMPLE WEIGHTS (regency + district priors)
    # =====================================================
    if "subprov_name" not in train_df.columns:
        train_df["subprov_name"] = ""
    if "district_name" not in train_df.columns:
        train_df["district_name"] = ""
    if "district_name_3" not in train_df.columns:
        train_df["district_name_3"] = ""

    reg_norm = (
        train_df["subprov_name"]
        .astype(str)
        .str.replace(r"[\s_]+", "", regex=True)
        .str.lower()
    )
    is_tabanan = reg_norm.str.contains("tabanan", na=False)
    is_gianyar = reg_norm.str.contains("gianyar", na=False)
    is_buleleng = reg_norm.str.contains("buleleng", na=False)
    is_badung = reg_norm.str.contains("badung", na=False)
    is_jembrana = reg_norm.str.contains("jembrana", na=False)
    is_bangli = reg_norm.str.contains("bangli", na=False)
    is_klungkung = reg_norm.str.contains("klungkung", na=False)
    is_karang = reg_norm.str.contains("karangasem", na=False)
    is_denpasar = reg_norm.str.contains("denpasar", na=False)
    is_rice = (y_train == 1)
    is_nonrice = (y_train == 0)

    sample_weight = np.ones(len(train_df), dtype="float32")
    # parity with reference weights in main_ML.py
    sample_weight[is_rice & (is_tabanan | is_gianyar)] *= 3.0
    sample_weight[is_rice & (is_buleleng | is_badung)] *= 2.5
    sample_weight[is_rice & (is_bangli | is_klungkung | is_jembrana)] *= 1.5
    sample_weight[is_rice & (is_denpasar | is_karang)] *= 1.0
    sample_weight[is_nonrice & (is_tabanan | is_gianyar)] *= 1.0
    sample_weight[is_nonrice & (is_buleleng | is_badung)] *= 1.2
    sample_weight[is_nonrice & (is_bangli | is_klungkung | is_jembrana)] *= 1.5
    sample_weight[is_nonrice & is_karang] *= 2.5
    sample_weight[is_nonrice & is_denpasar] *= 3.0

    label_rasters = [
        {
            "path": str(
                Path(
                    config_store.get_str(
                        "BALI_LABEL_SEASON1_TIF",
                        str(paths.season1_training_tif if paths.season1_training_tif.exists() else (paths.data_dir / "1st_season_10m.tif")),
                    )
                )
            ),
            "class_band": 1,
        },
        {
            "path": str(
                Path(
                    config_store.get_str(
                        "BALI_LABEL_SEASON2_TIF",
                        str(paths.season2_training_tif if paths.season2_training_tif.exists() else (paths.data_dir / "2nd_season_10m.tif")),
                    )
                )
            ),
            "class_band": 1,
        },
    ]
    dist_frac_dict_4 = _compute_district_rice_fraction_from_rasters(
        district_gdf,
        label_rasters,
        district_field=district_field,
        logger=log,
    )
    with open(dist_frac_json, "w") as f:
        json.dump({k: float(v) for k, v in dist_frac_dict_4.items()}, f)

    dist_frac_dict_3: Dict[str, float] = {}
    if district_gdf_ind3 is not None:
        dist_frac_dict_3 = _compute_district_rice_fraction_from_rasters(
            district_gdf_ind3,
            label_rasters,
            district_field=district_field_ind3,
            logger=log,
        )
        with open(dist_frac_json_ind3, "w") as f:
            json.dump({k: float(v) for k, v in dist_frac_dict_3.items()}, f)

    dist_frac_train = train_df["district_name"].astype(str).map(dist_frac_dict_4)
    use_ind3 = is_buleleng | is_badung | is_bangli | is_jembrana | is_klungkung
    if dist_frac_dict_3:
        dist_frac_ind3 = train_df["district_name_3"].astype(str).map(dist_frac_dict_3)
        dist_frac_train = dist_frac_train.where(~use_ind3, dist_frac_ind3)
    dist_frac_train = dist_frac_train.fillna(0.0)
    no_rice_zone = (dist_frac_train == 0.0) & (~(is_tabanan | is_gianyar))
    sample_weight[no_rice_zone & is_nonrice] *= 5.0
    sample_weight[no_rice_zone & is_rice] *= 0.5

    # default params defined as https://github.com/WRI-Indonesia/wri-rice-mapper/blob/main/main_ML.py within xgb_model variable
    params = {
        "n_estimators": 500,
        "learning_rate": 0.05,
        "max_depth": 10,
        "subsample": 0.85,
        "colsample_bytree": 0.8,
        "eval_metric": "logloss",
        "random_state": 42,
        "n_jobs": -1,
    }
    if cfg.xgb_params:
        params.update(cfg.xgb_params)

    log.info(
        f"[rice_mapper_lib] train_xgb: fitting XGBoost train_rows={len(train_df)} "
        f"test_rows={len(test_df)} features={len(feature_cols)}"
    )
    model = XGBClassifier(**params)
    model.fit(X_train.astype("float32"), y_train, sample_weight=sample_weight)

    y_pred = model.predict(X_test.astype("float32"))
    y_proba = model.predict_proba(X_test.astype("float32"))[:, 1]
    eval_accuracy = float(accuracy_score(y_test, y_pred)) if len(test_df) else None
    eval_recall = float(recall_score(y_test, y_pred, zero_division=0)) if len(test_df) else None
    eval_f1 = float(f1_score(y_test, y_pred, zero_division=0)) if len(test_df) else None
    log.info("[rice_mapper_lib] train_xgb: classification report")
    try:
        log.info(classification_report(y_test, y_pred, digits=3, zero_division=0))
        log.info(f"[rice_mapper_lib] train_xgb: confusion matrix\n{confusion_matrix(y_test, y_pred)}")
        if eval_accuracy is not None:
            log.info(
                f"[rice_mapper_lib] train_xgb: accuracy={eval_accuracy:.4f} "
                f"recall={eval_recall:.4f} f1={eval_f1:.4f}"
            )
    except Exception:
        pass

    # Suggested thresholds (saved for inference diagnostics)
    ndvi_thresholds: Dict[str, Any] = {}
    lswi_thresholds: Dict[str, Any] = {}
    ndvi_rng_col = f"ndvi_{data_year}_range"
    ndvi_max_col = f"ndvi_{data_year}_max"
    ndvi_min_col = f"ndvi_{data_year}_min"
    lswi_rng_col = f"lswi_{data_year}_range"
    lswi_max_col = f"lswi_{data_year}_max"
    lswi_min_col = f"lswi_{data_year}_min"

    ndvi_thresh_df = (
        agg.dropna(subset=[c for c in [ndvi_min_col, ndvi_max_col, ndvi_rng_col] if c in agg.columns])
        .groupby("pixel_id", as_index=False)[[label_col, ndvi_min_col, ndvi_max_col, ndvi_rng_col]]
        .first()
        if all(c in agg.columns for c in [ndvi_min_col, ndvi_max_col, ndvi_rng_col])
        else pd.DataFrame()
    )
    if not ndvi_thresh_df.empty:
        rice_ndvi = ndvi_thresh_df[ndvi_thresh_df[label_col] == 1]
        ndvi_thresholds = {
            "ndvi_range_min": _q(rice_ndvi[ndvi_rng_col], 10) if not rice_ndvi.empty else np.nan,
            "ndvi_range_min_p10": _q(rice_ndvi[ndvi_rng_col], 10) if not rice_ndvi.empty else np.nan,
            "peak_min": _q(rice_ndvi[ndvi_max_col], 10) if not rice_ndvi.empty else np.nan,
            "valley_max": _q(rice_ndvi[ndvi_min_col], 90) if not rice_ndvi.empty else np.nan,
            "ndvi_range_thresh_p10": _q(rice_ndvi[ndvi_rng_col], 10) if not rice_ndvi.empty else np.nan,
        }

    lswi_thresh_df = (
        agg.dropna(subset=[c for c in [lswi_min_col, lswi_max_col, lswi_rng_col] if c in agg.columns])
        .groupby("pixel_id", as_index=False)[[label_col, lswi_min_col, lswi_max_col, lswi_rng_col]]
        .first()
        if all(c in agg.columns for c in [lswi_min_col, lswi_max_col, lswi_rng_col])
        else pd.DataFrame()
    )
    if not lswi_thresh_df.empty:
        rice_lswi = lswi_thresh_df[lswi_thresh_df[label_col] == 1]
        lswi_thresholds = {
            "lswi_range_min": _q(rice_lswi[lswi_rng_col], 10) if not rice_lswi.empty else np.nan,
            "peak_min": _q(rice_lswi[lswi_max_col], 10) if not rice_lswi.empty else np.nan,
            "valley_max": _q(rice_lswi[lswi_min_col], 90) if not rice_lswi.empty else np.nan,
            "lswi_min_noncore": _q(rice_lswi[lswi_min_col], 10) if not rice_lswi.empty else np.nan,
            "lswi_min_noncore_p10": _q(rice_lswi[lswi_min_col], 10) if not rice_lswi.empty else np.nan,
        }

    # Post-processed evaluation parity with reference main_ML.py
    ndvi_range_thresh = ndvi_thresholds.get("ndvi_range_thresh_p10", np.nan)
    lswi_min_noncore = lswi_thresholds.get("lswi_min_noncore", np.nan)
    elev_min = 0.0
    elev_max = 800.0
    slope_max_deg = 15.0

    reg_norm_test = (
        test_df["subprov_name"].astype(str).str.lower().str.replace(r"[\s_]+", "", regex=True)
        if "subprov_name" in test_df.columns
        else pd.Series("", index=test_df.index)
    )
    is_karang_test = reg_norm_test.str.contains("karangasem", na=False)
    is_denpasar_test = reg_norm_test.str.contains("denpasar", na=False)
    thresh_test = np.full(len(y_proba), 0.40, dtype=float)
    thresh_test[is_karang_test | is_denpasar_test] = 0.65
    y_pred_thresh = (y_proba >= thresh_test).astype(np.uint8)

    ndvi_rng_test = test_df.get(ndvi_rng_col, pd.Series(np.nan, index=test_df.index)).to_numpy(float)
    valid_ndvi = np.isfinite(ndvi_rng_test)
    if np.isfinite(ndvi_range_thresh):
        valid_ndvi &= (ndvi_rng_test > float(ndvi_range_thresh))

    if {"slope_deg", "elevation"}.issubset(test_df.columns):
        slope_t = pd.to_numeric(test_df["slope_deg"], errors="coerce").to_numpy(float)
        elev_t = pd.to_numeric(test_df["elevation"], errors="coerce").to_numpy(float)
        valid_topo = (
            np.isfinite(slope_t) & np.isfinite(elev_t) &
            (slope_t <= slope_max_deg) &
            (elev_t >= elev_min) & (elev_t <= elev_max)
        )
    else:
        valid_topo = np.ones(len(test_df), dtype=bool)

    reg_norm_clean = reg_norm_test.str.replace(r"[\s_]+", "", regex=True)
    is_core_test = reg_norm_clean.isin(core_regencies)
    is_noncore_test = ~is_core_test
    lswi_min_test = test_df.get(lswi_min_col, pd.Series(np.nan, index=test_df.index)).to_numpy(float)
    valid_lswi = np.ones(len(test_df), dtype=bool)
    if np.isfinite(lswi_min_noncore):
        valid_lswi = np.where(
            is_noncore_test,
            np.isfinite(lswi_min_test) & (lswi_min_test >= float(lswi_min_noncore)),
            True,
        )
    valid_mask = valid_ndvi & valid_topo & valid_lswi
    y_pred_post = np.where(valid_mask, y_pred_thresh, 0).astype(np.uint8)
    eval_post_f1 = float(f1_score(y_test, y_pred_post, zero_division=0)) if len(test_df) else None

    try:
        log.info("[rice_mapper_lib] train_xgb: post-processed classification report")
        log.info(classification_report(y_test, y_pred_post, digits=3, zero_division=0))
        log.info(f"[rice_mapper_lib] train_xgb: post-processed confusion matrix\n{confusion_matrix(y_test, y_pred_post)}")
        if eval_post_f1 is not None:
            log.info(f"[rice_mapper_lib] train_xgb: post-processed f1={eval_post_f1:.4f}")
    except Exception:
        pass

    artifact = {
        "model": model,
        "feature_cols": feature_cols,
        "feature_medians": medians,
        "trained_at": datetime.utcnow().isoformat() + "Z",
        "model_type": "XGBoost",
        "model_params": model.get_params(),
        "subprov_categories": subprov_cats,
        "aoi_names": paths.aoi_names or [paths.aoi_slug],
        "ndvi_thresholds": ndvi_thresholds,
        "lswi_thresholds": lswi_thresholds,
    }
    joblib.dump(artifact, model_out)

    log.info(f"[rice_mapper_lib] train_xgb: saved model to {model_out}")

    return {
        "model_path": str(model_out),
        "rows": int(len(agg)),
        "train_rows": int(len(train_df)),
        "test_rows": int(len(test_df)),
        "features": len(feature_cols),
        "label_col": label_col,
        "subprov_categories": subprov_cats,
        "district_frac_json": str(dist_frac_json),
        "district_frac_json_ind3": str(dist_frac_json_ind3),
        "accuracy": eval_accuracy,
        "recall": eval_recall,
        "f1": eval_f1,
        "f1_postprocessed": eval_post_f1,
        "inputs": {
            "s1_pixels": str(s1_path),
            "ndvi": str(ndvi_path),
            "lswi": str(lswi_path),
            "dem": str(dem_path),
            "template": str(template_tif),
            "subprov_shp": str(subprov_shp),
            "district_shp": str(district_shp),
        },
    }
