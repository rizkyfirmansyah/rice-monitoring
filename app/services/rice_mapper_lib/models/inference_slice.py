"""
Per-shard XGBoost rice inference.

Equivalent to the reference repo's ``run_inference_slice.py`` (one Sentinel-1
time-series parquet shard in → ``infer_slice_XXXX_xgb.parquet`` out). The batch
runner is ``run_inference_array`` in ``rice_mapper_lib.service`` (in-process
parallelism), analogous to ``scripts/run_inference_array.sh`` /
``scripts/slurm/submit_inference_array.sh`` launching one Python process per
slice id.

Inputs/outputs (defaults via ``RiceMapperPaths``):
  - ``results/{aoi}_ts_12d_sg_shards/ts_slice_{id:04d}.parquet``
  - ``results/{aoi}_infer_shards/infer_slice_{id:04d}_xgb.parquet``
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import io
from pathlib import Path
from typing import Any, Dict, Optional

import geopandas as gpd
import joblib
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.dataset as ds
import rasterio
from skimage.morphology import remove_small_holes, remove_small_objects

from .paths import RiceMapperPaths
from app.services import config_store

std_logger = logging.getLogger(__name__)
_MODEL_CACHE: Dict[str, tuple[float, bytes]] = {}


def _clean_cat(s: str) -> str:
    s = str(s).strip()
    s = re.sub(r"\s+", "_", s)
    s = re.sub(r"[^0-9A-Za-z_]", "", s)
    return s


def _split_csv(s):
    if s is None:
        return []
    return [x.strip() for x in str(s).split(",") if x.strip()]


def _resolve_threshold(
    cfg_value: Any,
    artifact_value: Any,
    fallback: float,
) -> float:
    # Priority: artifact-derived threshold -> config/env override -> hard fallback.
    try:
        av = float(artifact_value)
        if np.isfinite(av):
            return av
    except Exception:
        pass
    try:
        cv = float(cfg_value)
        if np.isfinite(cv):
            return cv
    except Exception:
        pass
    return float(fallback)


def _first_finite_from_dict(d: Optional[Dict[str, Any]], keys: tuple[str, ...]) -> Optional[float]:
    if not d:
        return None
    for k in keys:
        v = d.get(k)
        try:
            f = float(v)
            if np.isfinite(f):
                return f
        except (TypeError, ValueError):
            continue
    return None


def _one_hot_fixed(series, prefix, categories):
    if categories is None or len(categories) == 0:
        return pd.DataFrame(index=series.index)
    s = pd.Categorical(series, categories=categories)
    d = pd.get_dummies(s, prefix=prefix).astype("uint8")
    want = [f"{prefix}_{c}" for c in categories]
    return d.reindex(columns=want, fill_value=0)


def _prepare_X(df, feature_cols, medians):
    for c in feature_cols:
        if c not in df.columns:
            df[c] = np.nan
    X = df[feature_cols].replace([np.inf, -np.inf], np.nan)
    X = X.fillna(medians.to_dict())
    return X.astype("float32")


def _to_datetime_mixed(series: pd.Series, *, utc: bool = True) -> pd.Series:
    try:
        return pd.to_datetime(series, utc=utc, format="mixed", errors="coerce")
    except Exception:
        return pd.to_datetime(series, utc=utc, errors="coerce")


def _resolve_id_column(names: set[str]) -> Optional[str]:
    for col in ("pixel_id", "grid_id", "gridid", "id"):
        if col in names:
            return col
    return None


def _add_minmaxrange(df, filepath, band_prefix, data_year):
    out_min = f"{band_prefix}_{data_year}_min"
    out_max = f"{band_prefix}_{data_year}_max"
    out_rng = f"{band_prefix}_{data_year}_range"

    if not filepath or not os.path.isfile(filepath):
        df[out_min] = np.nan
        df[out_max] = np.nan
        df[out_rng] = np.nan
        return df

    dset = ds.dataset(str(filepath), format="parquet")
    schema_names = set(dset.schema.names or [])
    id_col = _resolve_id_column(schema_names)
    if id_col is None:
        df[out_min] = np.nan
        df[out_max] = np.nan
        df[out_rng] = np.nan
        return df

    band_cols = [c for c in schema_names if c.startswith(f"{band_prefix}_b")]
    if not band_cols:
        df[out_min] = np.nan
        df[out_max] = np.nan
        df[out_rng] = np.nan
        return df

    pix_ids = pd.to_numeric(df["pixel_id"], errors="coerce").dropna().astype("int64").unique().tolist()
    if not pix_ids:
        df[out_min] = np.nan
        df[out_max] = np.nan
        df[out_rng] = np.nan
        return df
    cols = [id_col] + sorted(band_cols)
    filt = ds.field(id_col).isin(pa.array(pix_ids))
    dat = dset.to_table(filter=filt, columns=cols).to_pandas()
    if id_col != "pixel_id":
        dat = dat.rename(columns={id_col: "pixel_id"})
    dat["pixel_id"] = pd.to_numeric(dat["pixel_id"], errors="coerce")
    dat = dat.dropna(subset=["pixel_id"]).copy()
    dat["pixel_id"] = dat["pixel_id"].astype("int64")
    dat = dat.drop_duplicates("pixel_id")
    if dat.empty:
        df[out_min] = np.nan
        df[out_max] = np.nan
        df[out_rng] = np.nan
        return df

    arr = dat[band_cols].to_numpy(dtype="float32")
    valid_row = np.isfinite(arr).any(axis=1)

    vmin = np.full(len(arr), np.nan, dtype="float32")
    vmax = np.full(len(arr), np.nan, dtype="float32")
    vrng = np.full(len(arr), np.nan, dtype="float32")

    if valid_row.any():
        arr_v = arr[valid_row]
        vmin[valid_row] = np.nanmin(arr_v, axis=1)
        vmax[valid_row] = np.nanmax(arr_v, axis=1)
        vrng[valid_row] = vmax[valid_row] - vmin[valid_row]

    stats = pd.DataFrame({"pixel_id": dat["pixel_id"].values, out_min: vmin, out_max: vmax, out_rng: vrng})
    return df.merge(stats, on="pixel_id", how="left")


def _rasterize(arr1d, agg, H, W, fill=0, dtype=np.uint8):
    out2d = np.full((H, W), fill, dtype=dtype)
    rr = agg["row"].to_numpy(np.int64)
    cc = agg["col"].to_numpy(np.int64)
    m = (rr >= 0) & (rr < H) & (cc >= 0) & (cc < W)
    out2d[rr[m], cc[m]] = arr1d[m]
    return out2d


def _derasterize(arr2d, agg):
    rr = agg["row"].to_numpy(np.int64)
    cc = agg["col"].to_numpy(np.int64)
    vals = np.zeros(len(agg), dtype=arr2d.dtype)
    m = (rr >= 0) & (rr < arr2d.shape[0]) & (cc >= 0) & (cc < arr2d.shape[1])
    vals[m] = arr2d[rr[m], cc[m]]
    return vals


def _load_model_artifact_cached(model_p: Path) -> Dict[str, Any]:
    """
    Return a fresh model artifact object per call.

    XGBoost sklearn estimators are not safe to share across concurrent threads for
    predict/proba calls in some versions. We cache serialized bytes by mtime, then
    deserialize into a new object for each slice worker.
    """
    key = str(model_p.resolve())
    mtime = float(model_p.stat().st_mtime)
    cached = _MODEL_CACHE.get(key)
    if cached and float(cached[0]) == mtime:
        return joblib.load(io.BytesIO(cached[1]))
    with open(model_p, "rb") as f:
        blob = f.read()
    _MODEL_CACHE[key] = (mtime, blob)
    return joblib.load(io.BytesIO(blob))


def _pixel_admin_cache_path(paths: RiceMapperPaths, aoi_name: str) -> Path:
    return paths.results_dir / f"{aoi_name}_pixel_admin_lookup.parquet"


def _pixel_id_list(pixel_ids: Optional[Any]) -> list[int]:
    if pixel_ids is None:
        return []
    return (
        pd.Series(pixel_ids, dtype="int64")
        .dropna()
        .astype("int64")
        .unique()
        .tolist()
    )


def _load_pixel_admin_cache(
    cache_path: Path,
    *,
    required: set[str],
    pixel_ids: Optional[Any] = None,
) -> Optional[pd.DataFrame]:
    try:
        dset = ds.dataset(str(cache_path), format="parquet")
        names = set(dset.schema.names or [])
        if not required.issubset(names):
            return None
        cols = sorted(required)
        pix = _pixel_id_list(pixel_ids)
        if pix:
            # Chunk isin() to keep Arrow filter planning cheap for large AOIs.
            parts: list[pd.DataFrame] = []
            step = 50000
            for i in range(0, len(pix), step):
                filt = ds.field("pixel_id").isin(pa.array(pix[i : i + step], type=pa.int64()))
                part = dset.to_table(columns=cols, filter=filt).to_pandas()
                if not part.empty:
                    parts.append(part)
            if not parts:
                return pd.DataFrame(columns=cols)
            out = pd.concat(parts, ignore_index=True)
            return out.drop_duplicates("pixel_id")
        return dset.to_table(columns=cols).to_pandas()
    except Exception:
        return None


def _try_claim_admin_cache_lock(lock_path: Path, logger: Any) -> tuple[Optional[int], bool]:
    """
    Claim exclusive lock for pixel-admin cache build.

    Reclaims locks left behind by OOM/SIGKILL (stale mtime or dead PID).
    """
    stale_s = max(60, int(config_store.get_int("PIXEL_ADMIN_CACHE_LOCK_STALE_SECONDS", 3600) or 3600))

    def _claim() -> tuple[Optional[int], bool]:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode("utf-8"))
            return fd, True
        except FileExistsError:
            return None, False

    fd, ok = _claim()
    if ok:
        return fd, True

    # Reclaim if lock is stale or owner PID is gone.
    try:
        age_s = time.time() - float(lock_path.stat().st_mtime)
        owner_pid = None
        try:
            raw = lock_path.read_text(encoding="utf-8").strip()
            owner_pid = int(raw) if raw else None
        except Exception:
            owner_pid = None
        owner_alive = False
        if owner_pid and owner_pid > 0:
            try:
                os.kill(owner_pid, 0)
                owner_alive = True
            except OSError:
                owner_alive = False
        if (not owner_alive) or age_s >= stale_s:
            logger.warning(
                f"[rice_mapper_lib] inference: reclaiming stale pixel-admin lock "
                f"age_s={age_s:.0f} owner_pid={owner_pid} alive={owner_alive}"
            )
            try:
                lock_path.unlink(missing_ok=True)
            except Exception:
                pass
            return _claim()
    except Exception:
        pass
    return None, False


def _sjoin_admin_chunk(
    chunk: pd.DataFrame,
    *,
    transform: Any,
    tpl_crs: Any,
    reg: Optional[gpd.GeoDataFrame],
    regency_field: str,
    dist: Optional[gpd.GeoDataFrame],
    district_field: str,
    dist3: Optional[gpd.GeoDataFrame],
    district_field_ind3: str,
) -> pd.DataFrame:
    rr = pd.to_numeric(chunk["row"], errors="coerce").fillna(-1).astype(np.int64).to_numpy()
    cc = pd.to_numeric(chunk["col"], errors="coerce").fillna(-1).astype(np.int64).to_numpy()
    xs, ys = rasterio.transform.xy(transform, rr, cc, offset="center")
    pts = gpd.GeoDataFrame(
        chunk[["pixel_id"]].copy(),
        geometry=gpd.points_from_xy(xs, ys),
        crs=tpl_crs,
    )
    out = chunk[["pixel_id"]].copy()
    out["regency_name"] = ""
    out["district_name"] = ""
    out["district_name_3"] = ""
    if reg is not None:
        join = gpd.sjoin(pts, reg[[regency_field, "geometry"]], predicate="within", how="left")
        out["regency_name"] = join[regency_field].fillna("").astype(str).values
    if dist is not None:
        join = gpd.sjoin(pts, dist[[district_field, "geometry"]], predicate="within", how="left")
        out["district_name"] = join[district_field].fillna("").astype(str).map(_clean_cat).values
    if dist3 is not None:
        join = gpd.sjoin(pts, dist3[[district_field_ind3, "geometry"]], predicate="within", how="left")
        out["district_name_3"] = join[district_field_ind3].fillna("").astype(str).map(_clean_cat).values
    return out


def _build_or_load_pixel_admin_lookup(
    *,
    paths: RiceMapperPaths,
    aoi_name: str,
    dem_p: Path,
    tpl_crs: Any,
    transform: Any,
    reg_shp: Path,
    regency_field: str,
    dist_shp: Path,
    district_field: str,
    dist3_shp: Path,
    district_field_ind3: str,
    logger: Any,
    pixel_ids: Optional[Any] = None,
) -> Optional[pd.DataFrame]:
    cache_path = _pixel_admin_cache_path(paths, aoi_name)
    lock_path = cache_path.with_suffix(cache_path.suffix + ".lock")
    required = {"pixel_id", "regency_name", "district_name", "district_name_3"}
    if cache_path.exists():
        loaded = _load_pixel_admin_cache(cache_path, required=required, pixel_ids=pixel_ids)
        if loaded is not None:
            return loaded

    # Ensure only one worker builds admin cache. Others wait and then reuse it.
    lock_fd, have_lock = _try_claim_admin_cache_lock(lock_path, logger)
    if have_lock:
        logger.info(f"[rice_mapper_lib] inference: building pixel-admin cache {cache_path}")

    if not have_lock:
        wait_s = int(config_store.get_int("PIXEL_ADMIN_CACHE_WAIT_SECONDS", 180))
        started = time.time()
        last_log = 0.0
        while time.time() - started < wait_s:
            if cache_path.exists():
                loaded = _load_pixel_admin_cache(cache_path, required=required, pixel_ids=pixel_ids)
                if loaded is not None:
                    logger.info(
                        f"[rice_mapper_lib] inference: reusing pixel-admin cache {cache_path}"
                    )
                    return loaded
            now = time.time()
            if now - last_log >= 10:
                logger.info(
                    f"[rice_mapper_lib] inference: waiting for pixel-admin cache build {cache_path}"
                )
                last_log = now
            time.sleep(2.0)
        logger.warning(
            "[rice_mapper_lib] inference: cache wait timeout; proceeding without shared cache "
            "(slice-level spatial join fallback)."
        )
        return None

    if not dem_p.exists():
        return None
    try:
        dem_set = ds.dataset(str(dem_p), format="parquet")
        need = [c for c in ["pixel_id", "row", "col"] if c in set(dem_set.schema.names or [])]
        if len(need) < 3:
            return None

        chunk_rows = max(
            10000,
            int(config_store.get_int("PIXEL_ADMIN_CACHE_CHUNK_ROWS", 200000) or 200000),
        )
        reg = gpd.read_file(reg_shp).to_crs(tpl_crs) if reg_shp.exists() else None
        dist = gpd.read_file(dist_shp).to_crs(tpl_crs) if dist_shp.exists() else None
        dist3 = gpd.read_file(dist3_shp).to_crs(tpl_crs) if dist3_shp.exists() else None

        parts: list[pd.DataFrame] = []
        seen = 0
        # Stream DEM coords so large AOIs never hold a full-AOI GeoDataFrame + 3 sjoins.
        scanner = dem_set.scanner(columns=need, batch_size=chunk_rows)
        for batch_i, batch in enumerate(scanner.to_batches(), start=1):
            chunk = batch.to_pandas().drop_duplicates("pixel_id")
            if chunk.empty:
                continue
            out_chunk = _sjoin_admin_chunk(
                chunk,
                transform=transform,
                tpl_crs=tpl_crs,
                reg=reg,
                regency_field=regency_field,
                dist=dist,
                district_field=district_field,
                dist3=dist3,
                district_field_ind3=district_field_ind3,
            )
            parts.append(out_chunk)
            seen += len(out_chunk)
            logger.info(
                f"[rice_mapper_lib] inference: pixel-admin cache progress "
                f"batch={batch_i} rows={seen} chunk_rows={chunk_rows}"
            )
            del chunk, out_chunk

        if not parts:
            return None
        out = pd.concat(parts, ignore_index=True).drop_duplicates("pixel_id")
        del parts
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        out.to_parquet(cache_path, index=False)
        logger.info(f"[rice_mapper_lib] inference: wrote pixel-admin lookup cache {cache_path} rows={len(out)}")
        pix = _pixel_id_list(pixel_ids)
        if pix:
            want = set(pix)
            return out[out["pixel_id"].isin(want)].copy()
        return out
    except Exception as e:
        logger.warning(f"[rice_mapper_lib] inference: failed to build pixel-admin cache: {e}")
        return None
    finally:
        if lock_fd is not None:
            try:
                os.close(lock_fd)
            except Exception:
                pass
        if have_lock:
            try:
                lock_path.unlink(missing_ok=True)
            except Exception:
                pass


def run_inference_slice(
    *,
    paths: RiceMapperPaths,
    slice_id: int,
    template_tif: Optional[str] = None,
    ts_shards_dir: Optional[str] = None,
    out_dir: Optional[str] = None,
    xgb_model_path: Optional[str] = None,
    dem_parquet: Optional[str] = None,
    ndvi_parquet: Optional[str] = None,
    lswi_parquet: Optional[str] = None,
    regency_shp: Optional[str] = None,
    regency_field: str = "district",
    district_shp: Optional[str] = None,
    district_field: str = "village",
    district_rice_json: Optional[str] = None,
    district_shp_ind3: Optional[str] = None,
    district_field_ind3: str = "subdist",
    district_rice_json_ind3: Optional[str] = None,
    keep_only_direction: Optional[str] = None,
    data_year: Optional[int] = None,
    skip_if_exists: bool = True,
    cpu_threads: Optional[int] = None,
    model_n_jobs: Optional[int] = None,
    logger: Optional[Any] = None,
) -> str:
    """
    Returns the output parquet path.

    data_year: suffix year for NDVI/LSWI columns (ndvi_{year}_*, lswi_{year}_*) and hard-rule stats.
    Must match the trained model's feature_cols. Use the user's selected campaign / composite year,
    not the wall-clock year. When None, uses env DATA_YEAR (default 2024 if unset).
    """
    log = logger or std_logger
    paths.ensure_dirs()
    aoi_name = paths.aoi_slug
    if data_year is None:
        data_year = int(config_store.get_int("DATA_YEAR", 2024))
    else:
        data_year = int(data_year)

    tpl = Path(template_tif) if template_tif else (paths.boundaries_dir / "bali_10m_template.tif")
    ts_dir = Path(ts_shards_dir) if ts_shards_dir else (paths.results_dir / f"{aoi_name}_ts_12d_sg_shards")
    out_dir_p = Path(out_dir) if out_dir else (paths.results_dir / f"{aoi_name}_infer_shards")
    out_dir_p.mkdir(parents=True, exist_ok=True)

    # Model path resolution aligned with main_ML.py defaults + backward compatibility.
    model_candidates = []
    if xgb_model_path and str(xgb_model_path).strip():
        model_candidates.append(Path(str(xgb_model_path)))
    env_model_1 = config_store.get_str("XGB_MODEL_PATH", "")
    env_model_2 = config_store.get_str("BALI_OUT_XGB_MODEL", "")
    if env_model_1 and str(env_model_1).strip():
        model_candidates.append(Path(str(env_model_1)))
    if env_model_2 and str(env_model_2).strip():
        model_candidates.append(Path(str(env_model_2)))
    model_candidates.append(paths.results_dir / "models_v4" / f"xgb_rice_model_{aoi_name}.joblib")
    model_candidates.append(paths.results_dir / "model" / "xgb_rice_model.joblib")  # legacy fallback
    model_p = next((p for p in model_candidates if p.exists()), model_candidates[0])
    dem_p = Path(dem_parquet) if dem_parquet else (paths.boundaries_dir / "dem" / f"{aoi_name}_elev_slope.parquet")
    ndvi_p = Path(ndvi_parquet) if ndvi_parquet else paths.ndvi_inference_parquet
    lswi_p = Path(lswi_parquet) if lswi_parquet else paths.lswi_inference_parquet
    # WRI layout: single ndvi/_ndvi.parquet, lswi/_lswi.parquet for inference
    if not ndvi_p.exists() and (paths.ndvi_dir / "_ndvi.parquet").exists():
        ndvi_p = paths.ndvi_dir / "_ndvi.parquet"
    if not lswi_p.exists() and (paths.lswi_dir / "_lswi.parquet").exists():
        lswi_p = paths.lswi_dir / "_lswi.parquet"

    reg_shp = Path(regency_shp) if regency_shp else (paths.boundaries_dir / "administrative" / "district.shp")
    dist_shp = Path(district_shp) if district_shp else (paths.boundaries_dir / "administrative" / "village.shp")
    dist_json = Path(district_rice_json) if district_rice_json else (paths.results_dir / "district_rice_frac_IND_4.json")

    dist3_shp = Path(district_shp_ind3) if district_shp_ind3 else (paths.boundaries_dir / "administrative" / "sub_district.shp")
    dist3_json = Path(district_rice_json_ind3) if district_rice_json_ind3 else (paths.results_dir / "district_rice_frac_IND_3.json")

    keep_only_direction = keep_only_direction or config_store.get_str("KEEP_ONLY_DIRECTION", "descending")

    in_path = ts_dir / f"ts_slice_{int(slice_id):04d}.parquet"
    out_path = out_dir_p / f"infer_slice_{int(slice_id):04d}_xgb.parquet"
    if bool(skip_if_exists) and out_path.exists():
        log.info(f"[rice_mapper_lib] inference: File exists, skipping slice {int(slice_id):04d}.")
        return str(out_path)

    # Avoid CPU oversubscription when array runner launches multiple slices.
    if cpu_threads is not None and int(cpu_threads) > 0:
        t = str(int(cpu_threads))
        os.environ["OMP_NUM_THREADS"] = t
        os.environ["OPENBLAS_NUM_THREADS"] = t
        os.environ["MKL_NUM_THREADS"] = t
        os.environ["NUMEXPR_NUM_THREADS"] = t

    if not in_path.exists():
        log.warning(f"[rice_mapper_lib] inference: Missing slice: {in_path}")
        pd.DataFrame().to_parquet(out_path)
        return str(out_path)

    ts_set = ds.dataset(str(in_path), format="parquet")
    ts_cols = [c for c in ["pixel_id", "direction", "date", "VV_sg", "VH_sg", "VVVH_linear_sg", "row", "col"] if c in set(ts_set.schema.names or [])]
    df = ts_set.to_table(columns=ts_cols).to_pandas()
    if df.empty:
        pd.DataFrame().to_parquet(out_path)
        return str(out_path)

    if "pixel_id" not in df.columns:
        # Defensive: older/bad ts_slice shards may miss required columns.
        # Attempt to rebuild the missing timeseries slice and reload.
        log.warning(
            f"[rice_mapper_lib] inference: ts slice missing 'pixel_id' "
            f"(slice_id={int(slice_id):04d}) => attempting rebuild."
        )
        try:
            from .timeseries import run_timeseries_slice

            # Force rebuild: `run_timeseries_slice` skips if output exists,
            # so remove the bad shard first.
            try:
                if in_path.exists():
                    in_path.unlink()
            except Exception:
                pass

            run_timeseries_slice(
                paths=paths,
                slice_idx=int(slice_id),
                out_shards_dir=str(ts_dir),
                keep_only_direction=keep_only_direction,
                group_workers=1,
                logger=log,
            )
            ts_set2 = ds.dataset(str(in_path), format="parquet")
            ts_cols2 = [c for c in ["pixel_id", "direction", "date", "VV_sg", "VH_sg", "VVVH_linear_sg", "row", "col"] if c in set(ts_set2.schema.names or [])]
            df = ts_set2.to_table(columns=ts_cols2).to_pandas()
        except Exception as e:
            log.error(f"[rice_mapper_lib] inference: ts_slice rebuild failed: {e}")

    if "pixel_id" not in df.columns:
        # Still missing required column; write empty parquet to unblock pipelines.
        pd.DataFrame().to_parquet(out_path)
        return str(out_path)

    if keep_only_direction and "direction" in df.columns:
        df = df[df["direction"].str.lower() == str(keep_only_direction).lower()]
    if df.empty:
        pd.DataFrame().to_parquet(out_path)
        return str(out_path)

    log.info(
        f"[rice_mapper_lib] inference: slice {int(slice_id):04d} "
        f"ts_rows={len(df)} unique_pixels={int(df['pixel_id'].nunique())} "
        "(DEM/admin/predict next; can take minutes per slice)"
    )

    if "date" in df.columns:
        df["date"] = _to_datetime_mixed(df["date"], utc=True).dt.tz_convert(None)

    with rasterio.open(str(tpl)) as src:
        W, H = src.width, src.height
        transform = src.transform
        tpl_crs = src.crs

    # aggregate S1 per pixel
    gb = df.groupby("pixel_id", sort=False)
    agg_dict: Dict[str, Any] = {}
    if "row" in df.columns:
        agg_dict["row"] = "first"
    if "col" in df.columns:
        agg_dict["col"] = "first"
    agg_dict.update({"VV_sg": ["max", "min", "std"], "VH_sg": ["max", "min", "std"], "VVVH_linear_sg": ["max", "min", "std"]})

    agg = gb.agg(agg_dict)
    agg.columns = ["_".join([str(x) for x in col if x != ""]).strip("_") for col in agg.columns.to_flat_index()]
    agg = agg.reset_index()
    # Free timeseries rows before DEM/admin joins (peak memory hotspot on large AOIs).
    del df, gb

    # fallback row/col if missing (only valid if pixel_id encodes row*W+col)
    if "row" not in agg.columns or "col" not in agg.columns:
        log.warning("[rice_mapper_lib] inference: row/col missing; deriving from pixel_id == row*width + col")
        pid = pd.to_numeric(agg["pixel_id"], errors="coerce").fillna(-1).astype(np.int64)
        agg["row"] = (pid // W).astype(np.int32)
        agg["col"] = (pid % W).astype(np.int32)

    slice_pixel_ids = _pixel_id_list(agg["pixel_id"])

    # DEM merge + categorical bins + one-hot (slice pixels only — never load full AOI DEM).
    if dem_p.exists():
        dem_set = ds.dataset(str(dem_p), format="parquet")
        dem_schema = set(dem_set.schema.names or [])
        dem_id_col = _resolve_id_column(dem_schema)
        if dem_id_col is None:
            log.warning(f"[rice_mapper_lib] inference: DEM parquet has no id column; skipping DEM merge: {dem_p}")
        elif not slice_pixel_ids:
            log.warning("[rice_mapper_lib] inference: no pixel_ids for DEM merge; skipping")
        else:
            dem_cols = [c for c in [dem_id_col, "elevation", "slope_deg", "slope_pct", "row", "col"] if c in dem_schema]
            dem_parts: list[pd.DataFrame] = []
            step = 50000
            for i in range(0, len(slice_pixel_ids), step):
                filt = ds.field(dem_id_col).isin(
                    pa.array(slice_pixel_ids[i : i + step], type=pa.int64())
                )
                dem_parts.append(dem_set.to_table(columns=dem_cols, filter=filt).to_pandas())
            dem = pd.concat(dem_parts, ignore_index=True) if dem_parts else pd.DataFrame(columns=dem_cols)
            del dem_parts
            if dem_id_col != "pixel_id":
                dem = dem.rename(columns={dem_id_col: "pixel_id"})
            dem["pixel_id"] = pd.to_numeric(dem["pixel_id"], errors="coerce")
            dem = dem.dropna(subset=["pixel_id"]).copy()
            dem["pixel_id"] = dem["pixel_id"].astype("int64")
            dem = dem.drop_duplicates("pixel_id")
            dem = dem.drop(columns=[c for c in ["row", "col"] if c in dem.columns])
            if "slope_pct" in dem.columns:
                if "slope_deg" not in dem.columns or dem["slope_deg"].max() <= 1.0:
                    dem["slope_deg"] = dem["slope_pct"] * 100.0
            if "elevation" in dem.columns:
                e = dem["elevation"].astype("float64")
                dem["elev_cat"] = np.select([(e <= 500), (e <= 1000)], [1, 2], default=3).astype("float32")
            if "slope_deg" in dem.columns:
                sp = dem["slope_deg"].astype("float64")
                dem["slope_cat"] = np.select([(sp <= 5), (sp <= 15)], [1, 2], default=3).astype("float32")
            agg = agg.merge(dem, on="pixel_id", how="left")
            del dem
            elev_oh = _one_hot_fixed(agg.get("elev_cat", np.nan), "elevcat", [1, 2, 3])
            slope_oh = _one_hot_fixed(agg.get("slope_cat", np.nan), "slopecat", [1, 2, 3])
            agg = pd.concat([agg, elev_oh, slope_oh], axis=1)

    # spatial/admin lookup (cached; build is chunked to avoid full-AOI GeoDataFrame OOM)
    admin_lookup = _build_or_load_pixel_admin_lookup(
        paths=paths,
        aoi_name=aoi_name,
        dem_p=dem_p,
        tpl_crs=tpl_crs,
        transform=transform,
        reg_shp=reg_shp,
        regency_field=regency_field,
        dist_shp=dist_shp,
        district_field=district_field,
        dist3_shp=dist3_shp,
        district_field_ind3=district_field_ind3,
        logger=log,
        pixel_ids=slice_pixel_ids,
    )
    if admin_lookup is not None and not admin_lookup.empty:
        agg = agg.merge(admin_lookup, on="pixel_id", how="left")
        agg["regency_name"] = agg.get("regency_name", "").fillna("").astype(str)
        agg["district_name"] = agg.get("district_name", "").fillna("").astype(str)
        agg["district_name_3"] = agg.get("district_name_3", "").fillna("").astype(str)
    else:
        # fallback to direct spatial joins
        r = agg["row"].to_numpy()
        c = agg["col"].to_numpy()
        xs, ys = rasterio.transform.xy(transform, r, c, offset="center")
        pts = gpd.GeoDataFrame(agg[["pixel_id", "row", "col"]], geometry=gpd.points_from_xy(xs, ys), crs=tpl_crs)
        if reg_shp.exists():
            reg = gpd.read_file(reg_shp).to_crs(tpl_crs)
            join = gpd.sjoin(pts, reg[[regency_field, "geometry"]], predicate="within", how="left")
            agg["regency_name"] = join[regency_field].fillna("").astype(str)
        else:
            agg["regency_name"] = ""
        if dist_shp.exists():
            dist = gpd.read_file(dist_shp).to_crs(tpl_crs)
            join = gpd.sjoin(pts, dist[[district_field, "geometry"]], predicate="within", how="left")
            agg["district_name"] = join[district_field].fillna("").astype(str).map(_clean_cat)
        else:
            agg["district_name"] = ""
        if dist3_shp.exists():
            dist3 = gpd.read_file(dist3_shp).to_crs(tpl_crs)
            join3 = gpd.sjoin(pts, dist3[[district_field_ind3, "geometry"]], predicate="within", how="left")
            agg["district_name_3"] = join3[district_field_ind3].fillna("").astype(str).map(_clean_cat)
        else:
            agg["district_name_3"] = ""

    # NDVI/LSWI stats
    if not ndvi_p.exists():
        log.warning(f"[rice_mapper_lib] inference: NDVI parquet not found: {ndvi_p}. NDVI validation will be bypassed for core regencies only.")
    agg = _add_minmaxrange(agg, str(ndvi_p), "ndvi", data_year)
    
    if not lswi_p.exists():
        log.warning(f"[rice_mapper_lib] inference: LSWI parquet not found: {lswi_p}. LSWI validation will be bypassed for core regencies only.")
    agg = _add_minmaxrange(agg, str(lswi_p), "lswi", data_year)

    # model
    if not model_p.exists():
        seen = set()
        uniq = []
        for p in model_candidates:
            s = str(p)
            if s in seen:
                continue
            seen.add(s)
            uniq.append(s)
        cand_str = ", ".join(uniq)
        raise FileNotFoundError(
            f"XGBoost model not found. Checked: {cand_str}. "
            "Provide xgb_model_path or set XGB_MODEL_PATH / BALI_OUT_XGB_MODEL."
        )
    art = _load_model_artifact_cached(model_p)
    model = art["model"]
    if model_n_jobs is not None and int(model_n_jobs) > 0:
        try:
            model.set_params(n_jobs=int(model_n_jobs))
        except Exception:
            pass
    features = art["feature_cols"]
    medians = art["feature_medians"]
    subprov_cats = art.get("subprov_categories", [])
    feat_year: Optional[int] = None
    for col in features:
        m = re.search(r"^(?:ndvi|lswi)_(\d{4})_", str(col))
        if m:
            feat_year = int(m.group(1))
            break
    if feat_year is not None and int(feat_year) != int(data_year):
        log.warning(
            f"[rice_mapper_lib] inference: model expects NDVI/LSWI year {feat_year} "
            f"but data_year={data_year}. Feature columns will not match training; "
            f"set DATA_YEAR or step config data_year to {feat_year} (e.g. 2024 for reference main_ML)."
        )
    agg["subprov_name"] = agg["regency_name"].astype(str).map(_clean_cat)
    subprov_oh = _one_hot_fixed(agg["subprov_name"], "subprov", subprov_cats)
    agg = pd.concat([agg, subprov_oh], axis=1)
    X = _prepare_X(agg, features, medians)
    proba = model.predict_proba(X)[:, 1].astype("float32")

    # Per-regency ML threshold parity with run_inference_slice.py
    default_prob_thresh = float(config_store.get_float("DEFAULT_PROBABILITY_THRESHOLD", 0.40))
    strict_prob_thresh = float(config_store.get_float("STRICT_PROBABILITY_THRESHOLD", 0.65))
    reg_norm = (
        agg["regency_name"].astype(str).str.lower().str.replace(r"[\s_]+", "", regex=True).map(_clean_cat)
    )
    core_regencies = [
        _clean_cat(x).lower().replace("_", "")
        for x in _split_csv(config_store.get_str("CORE_REGENCIES", "Tabanan,Gianyar"))
    ]
    is_core = reg_norm.isin(core_regencies)
    thresh = np.full(len(reg_norm), default_prob_thresh, dtype=float)

    is_karang = reg_norm.str.contains("karangasem", na=False)
    is_denpasar = reg_norm.str.contains("denpasar", na=False)
    is_special = is_karang | is_denpasar
    thresh[is_special] = strict_prob_thresh

    pred = (proba >= thresh).astype(np.uint8)

    # main_ML / older joblib: ndvi_range_min is p10(rice ndvi_*_range), same numeric role as ndvi_range_thresh_p10.
    # Do not use lswi_range_min for LSWI hard rule — that is p10 of seasonal *range*, not *min* (see main_ML LSWI_MIN_NONCORE).
    ndvi_art = _first_finite_from_dict(
        art.get("ndvi_thresholds") or {},
        ("ndvi_range_thresh_p10", "ndvi_range_min_p10", "ndvi_range_min"),
    )
    lswi_art = _first_finite_from_dict(
        art.get("lswi_thresholds") or {},
        ("lswi_min_noncore", "lswi_min_noncore_p10"),
    )
    ndvi_range_thresh = _resolve_threshold(
        config_store.get_float("NDVI_RANGE_THRESH", 0.198),
        ndvi_art,
        0.198,
    )
    lswi_min_noncore = _resolve_threshold(
        config_store.get_float("LSWI_MIN_NONCORE", 0.04),
        lswi_art,
        0.04,
    )
    elev_min = float(config_store.get_float("ELEV_MIN", 0.0))
    elev_max = float(config_store.get_float("ELEV_MAX", 800.0))
    slope_max_deg = float(config_store.get_float("SLOPE_MAX_DEG", 15.0))

    ndvi_rng = agg.get(f"ndvi_{data_year}_range", np.nan).to_numpy(float)
    valid_ndvi = np.isfinite(ndvi_rng) & (ndvi_rng > ndvi_range_thresh)
    is_noncore = ~is_core

    # Warn if NDVI data is completely missing
    if np.all(~np.isfinite(ndvi_rng)):
        if log:
            log.warning(
                f"[rice_mapper_lib] inference: NDVI range data is completely missing/invalid. "
                "all pixels will fail NDVI validation."
            )

    if {"slope_deg", "elevation"}.issubset(agg.columns):
        slope = agg["slope_deg"].to_numpy(float)
        elev = agg["elevation"].to_numpy(float)
        pass_topo = np.isfinite(slope) & np.isfinite(elev) & (slope <= slope_max_deg) & (elev >= elev_min) & (elev <= elev_max)
        valid_topo = np.where(is_noncore, pass_topo, True)
    else:
        valid_topo = np.ones(len(agg), dtype=bool)

    lswi_min = agg.get(f"lswi_{data_year}_min", np.nan).to_numpy(float)
    valid_lswi = np.where(is_noncore, np.isfinite(lswi_min) & (lswi_min >= lswi_min_noncore), True)
    valid_mask = valid_ndvi & valid_topo & valid_lswi
    
    # Log validation statistics for debugging
    if log:
        log.info(
            f"[rice_mapper_lib] inference: validation stats - "
            f"total={len(agg)}, core={is_core.sum()}, noncore={is_noncore.sum()}, "
            f"valid_ndvi={valid_ndvi.sum()}, valid_topo={valid_topo.sum()}, valid_lswi={valid_lswi.sum()}, "
            f"valid_mask={valid_mask.sum()}, pred_before_rules={(pred > 0).sum()}, "
            f"ndvi_thresh={ndvi_range_thresh:.4f}, lswi_noncore_thresh={lswi_min_noncore:.4f}, "
            f"prob_default={default_prob_thresh:.2f}, prob_strict={strict_prob_thresh:.2f}"
        )
    pred = np.where(valid_mask, pred, 0).astype(np.uint8)
    proba = np.where(valid_mask, proba, 0.0).astype(np.float32)

    # district no-rice override
    if not dist_json.exists():
        raise RuntimeError(f"Could not locate weighting scheme json file: {dist_json}")

    dist_frac_4 = pd.Series(0.0, index=agg.index, dtype="float32")
    dist_frac_3 = pd.Series(0.0, index=agg.index, dtype="float32")
    if dist_json.exists():
        with open(dist_json) as f:
            dist_frac_dict_4 = json.load(f)
        dist_frac_4 = agg["district_name"].astype(str).map(dist_frac_dict_4).fillna(0.0).astype("float32")
    if dist3_json.exists():
        with open(dist3_json) as f:
            dist_frac_dict_3 = json.load(f)
        dist_frac_3 = agg["district_name_3"].astype(str).map(dist_frac_dict_3).fillna(0.0).astype("float32")

    reg_norm2 = reg_norm
    is_buleleng = reg_norm2.str.contains("buleleng", na=False)
    is_badung = reg_norm2.str.contains("badung", na=False)
    is_bangli = reg_norm2.str.contains("bangli", na=False)
    is_jembrana = reg_norm2.str.contains("jembrana", na=False)
    is_klungkung = reg_norm2.str.contains("klungkung", na=False)

    use_ind4 = is_special
    use_ind3 = is_buleleng | is_badung | is_bangli | is_jembrana | is_klungkung
    dist_frac = pd.Series(0.0, index=agg.index, dtype="float32")
    dist_frac[use_ind4] = dist_frac_4[use_ind4]
    dist_frac[use_ind3] = dist_frac_3[use_ind3]
    no_rice_zone = (dist_frac == 0.0) & is_noncore
    pred[no_rice_zone] = 0
    proba[no_rice_zone] = 0.0

    # morphology smoothing
    MIN_RICE_PATCH = config_store.get_int("MIN_RICE_PATCH", 10)
    MAX_HOLE_SIZE = config_store.get_int("MAX_HOLE_SIZE", 14)
    pred2d = _rasterize(pred.astype(np.uint8), agg, H, W, fill=0, dtype=np.uint8)
    rice = pred2d.astype(bool)
    rice_clean = remove_small_objects(rice, min_size=MIN_RICE_PATCH, connectivity=2)
    rice_clean = remove_small_holes(rice_clean, area_threshold=MAX_HOLE_SIZE, connectivity=2)
    pred_smooth2d = rice_clean.astype(np.uint8)
    pred = _derasterize(pred_smooth2d, agg).astype(np.uint8)

    pred = np.where(valid_mask, pred, 0).astype(np.uint8)
    proba = np.where(valid_mask, proba, 0.0).astype(np.float32)
    pred[no_rice_zone] = 0
    proba[no_rice_zone] = 0.0

    out = pd.DataFrame({"row": agg["row"].astype(np.int32), "col": agg["col"].astype(np.int32), "pred": pred, "prob": proba})
    out.to_parquet(out_path, index=False)
    log.info(f"[rice_mapper_lib] inference: wrote {out_path} rows={len(out)}")
    return str(out_path)



