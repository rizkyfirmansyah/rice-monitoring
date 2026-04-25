from __future__ import annotations

import logging
import os
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any, Iterable, List, Optional

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq
from scipy.signal import savgol_filter

from .paths import RiceMapperPaths
from app.services import config_store

std_logger = logging.getLogger(__name__)


class rpartial(partial):
    # reference: https://stackoverflow.com/a/11831662
    def __call__(self, *args, **kwargs):
        kw = self.keywords.copy()
        kw.update(kwargs)
        return self.func(*(args + self.args), **kw)


def _norm_gap(val):
    if val is None:
        return None
    if isinstance(val, pd.Timedelta):
        return val
    if isinstance(val, str):
        return pd.Timedelta(val)
    raise TypeError("max_interp_gap must be str or Timedelta")


def interpolate_with_max_gap(series: pd.Series, max_gap) -> pd.Series:
    max_gap = _norm_gap(max_gap)
    s = series.sort_index()
    out = s.astype("float64").copy()
    valid = out.dropna()
    if valid.empty:
        return out

    idx = valid.index.to_list()
    for i in range(len(idx) - 1):
        t0, t1 = idx[i], idx[i + 1]
        if (max_gap is None) or ((t1 - t0) <= max_gap):
            rng = out.loc[t0:t1].index
            if len(rng) <= 2:
                continue
            total = (t1 - t0).total_seconds()
            if total <= 0:
                continue
            secs = (rng - t0).total_seconds()
            y0, y1 = valid.at[t0], valid.at[t1]
            y = y0 + (y1 - y0) * (secs / total)
            out.loc[rng[1:-1]] = y[1:-1]
    return out


def best_sg_window(n_points: int, polyorder: int, target: int, min_w: int = 5) -> int:
    if n_points < (polyorder + 2):
        return 0
    cand = [w for w in range(min_w, min(n_points, target * 2) + 1) if (w % 2 == 1) and w > polyorder]
    return min(cand, key=lambda w: abs(w - target)) if cand else 0


def savgol_series(x: pd.Series, *, polyorder: int, target_window: int) -> pd.Series:
    vals = x.values.astype(float)
    n = len(vals)
    w = best_sg_window(n, polyorder, target_window)
    if w == 0 or n < w or np.isnan(vals).sum() > n - 3:
        return x
    return pd.Series(savgol_filter(vals, window_length=w, polyorder=polyorder, mode="interp"), index=x.index)


def resample_12d_median_anchor(g: pd.DataFrame, num_cols=None) -> pd.DataFrame:
    g = g.sort_values("date").set_index("date")
    keep = [c for c in num_cols if c in g.columns]
    if not keep or g.empty:
        return pd.DataFrame()
    start = g.index.min()
    g12 = g[keep].resample("12D", origin=start).median()
    g12 = g12.rename(columns={c: f"{c}_12d" for c in keep})
    g12["date"] = g12.index
    return g12.reset_index(drop=True)


def interpolate_block(block: pd.DataFrame, num_cols_12d=None, max_interp_gap: str = "48D") -> pd.DataFrame:
    block = block.sort_values("date").set_index("date")
    for c in num_cols_12d:
        if c in block.columns:
            block[c] = interpolate_with_max_gap(block[c], max_interp_gap).astype("float32")
    return block.reset_index()


def smooth_block(block: pd.DataFrame, base_cols=None, *, sg_polyorder: int, sg_target_window: int) -> pd.DataFrame:
    block = block.sort_values("date").copy()
    for base in base_cols:
        c = f"{base}_12d"
        if c in block.columns:
            block[c.replace("_12d", "_sg")] = savgol_series(
                block.set_index("date")[c], polyorder=sg_polyorder, target_window=sg_target_window
            ).values
    return block


def _ensure_keys_after_apply(res: pd.DataFrame, gkeys) -> pd.DataFrame:
    idx_names: List[str] = []
    if isinstance(res.index, pd.MultiIndex):
        idx_names = [n for n in res.index.names if n is not None]
    elif res.index.name is not None:
        idx_names = [res.index.name]
    if not idx_names:
        return res
    if any(k in res.columns for k in gkeys):
        return res.reset_index(drop=True)
    return res.reset_index()


def apply(inp_group, func=None):
    name, group_df = inp_group
    out = func(group_df)
    return name, out


def _to_datetime_mixed(series: pd.Series, *, utc: bool = True) -> pd.Series:
    try:
        return pd.to_datetime(series, utc=utc, format="mixed", errors="coerce")
    except Exception:
        return pd.to_datetime(series, utc=utc, errors="coerce")


def _gb_apply_multi(
    df: pd.DataFrame,
    gkeys,
    func,
    *,
    logger: Any,
    max_workers: Optional[int] = None,
    log_prefix: str = "",
):
    """
    Apply *func* per group. When *max_workers* > 1, uses processes (no per-group heartbeat).

    *log_prefix* should identify the timeseries slice and phase (e.g. "slice=0064 resample") so
    parallel slice workers do not produce ambiguous interleaved "group progress" lines.
    """
    groups = [(name, group) for name, group in df.groupby(gkeys, group_keys=True)]
    cpu_count = os.cpu_count() or 2
    default_group_workers = max(1, int(config_store.get_int("BALI_TS_GROUP_WORKERS", 1)))
    max_cpus = int(max_workers) if (max_workers is not None and int(max_workers) > 0) else default_group_workers
    max_cpus = max(1, max_cpus)
    dispatcher = rpartial(apply, func=func)
    prefix = f"{log_prefix} " if log_prefix else ""
    logger.info(f"[rice_mapper_lib] timeseries: {prefix}Number of groups = {len(groups)} (workers={max_cpus})")
    if len(groups) <= 1 or max_cpus <= 1:
        out_list = []
        heartbeat_every = max(1000, int(config_store.get_int("BALI_TS_GROUP_HEARTBEAT_EVERY", 10000)))
        for i, (name, group) in enumerate(groups, start=1):
            g_out = func(group)
            name_t = name if isinstance(name, tuple) else (name,)
            for x, y in zip(gkeys, name_t):
                if x not in g_out.columns:
                    g_out[x] = y
            out_list.append(g_out)
            if i % heartbeat_every == 0:
                logger.info(
                    f"[rice_mapper_lib] timeseries: {prefix}group progress {i}/{len(groups)} "
                    f"({(100.0 * i / max(1, len(groups))):.1f}%)"
                )
        if not out_list:
            return pd.DataFrame()
        out = pd.concat(out_list, ignore_index=True)
        return _ensure_keys_after_apply(out, gkeys)
    logger.info(
        f"[rice_mapper_lib] timeseries: {prefix}"
        f"using process pool (no per-group progress logs; set BALI_TS_MAX_WORKERS=1 for slice-serial + heartbeat)"
    )
    with ProcessPoolExecutor(max_cpus) as pool:
        results = dict(pool.map(dispatcher, groups, chunksize=max_cpus * 10))

    # Ensure group keys are present as columns even when group name is scalar
    # (e.g. gkeys=["pixel_id"] => group name is not a tuple).
    for name, frame in results.items():
        key_values = name if isinstance(name, tuple) else (name,)
        for x, y in zip(gkeys, key_values):
            if x not in frame.columns:
                frame[x] = y

    if results:
        out = pd.concat(results.values())
    else:
        out = pd.DataFrame()
    return _ensure_keys_after_apply(out, gkeys)


def run_timeseries_slice(
    *,
    paths: RiceMapperPaths,
    slice_idx: int,
    in_parquet: Optional[str] = None,
    slice_dir: Optional[str] = None,
    out_shards_dir: Optional[str] = None,
    keep_only_direction: Optional[str] = None,
    max_interp_gap: str = "48D",
    sg_polyorder: int = 2,
    sg_target_window: int = 9,
    group_workers: Optional[int] = 1,
    logger: Optional[Any] = None,
) -> Optional[str]:
    """
    Returns the output parquet path (or None if nothing to do).
    """
    log = logger or std_logger
    paths.ensure_dirs()

    keep_only_direction = keep_only_direction or config_store.get_str("BALI_KEEP_DIRECTION", "descending") or None

    in_parquet_p = (
        Path(in_parquet)
        if in_parquet
        else Path(config_store.get_str("BALI_PIXELS_DATASET", "")) or (paths.results_dir / f"s1_pixels_{paths.aoi_slug}_ds")
    )
    if not str(in_parquet_p) or str(in_parquet_p).strip() in (".", "./"):
        in_parquet_p = paths.results_dir / f"s1_pixels_{paths.aoi_slug}_ds"

    slice_dir_p = (
        Path(slice_dir)
        if slice_dir
        else Path(config_store.get_str("BALI_ID_SLICE_DIR", "")) or (paths.results_dir / f"id_slices_{paths.aoi_slug}")
    )
    if not str(slice_dir_p):
        slice_dir_p = paths.results_dir / f"id_slices_{paths.aoi_slug}"

    out_dir_p = (
        Path(out_shards_dir)
        if out_shards_dir
        else Path(config_store.get_str("BALI_TS_SHARDS_DIR", "")) or (paths.results_dir / f"{paths.aoi_slug}_ts_12d_sg_shards")
    )
    if not str(out_dir_p):
        out_dir_p = paths.results_dir / f"{paths.aoi_slug}_ts_12d_sg_shards"

    out_dir_p.mkdir(parents=True, exist_ok=True)

    # Keep BLAS from over-threading inside processes
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    os.environ.setdefault("MKL_NUM_THREADS", "1")
    os.environ.setdefault("NUMEXPR_NUM_THREADS", "1")

    sl = f"slice={int(slice_idx):04d}"
    slice_path = slice_dir_p / f"slice_{int(slice_idx):04d}.parquet"
    if not slice_path.exists():
        log.info(f"[rice_mapper_lib] timeseries: {sl} No slice file {slice_path}; nothing to do.")
        return None

    out_path = out_dir_p / f"ts_slice_{int(slice_idx):04d}.parquet"
    if out_path.exists():
        log.info(f"[rice_mapper_lib] timeseries: {sl} File exists, skipping processing.")
        return str(out_path)

    ids_tab = pq.read_table(str(slice_path))
    ids_arr = ids_tab["pixel_id"].to_numpy()
    if ids_arr.size == 0:
        log.info(f"[rice_mapper_lib] timeseries: {sl} Empty slice; nothing to do.")
        return None

    dataset = ds.dataset(str(in_parquet_p), format="parquet")
    filt = ds.field("pixel_id").isin(pa.array(ids_arr))

    want = ["pixel_id", "direction", "date", "VV", "VH", "row", "col", "subprov_name"]
    cols = [c for c in want if c in dataset.schema.names]
    tbl = dataset.to_table(filter=filt, columns=cols)
    df = tbl.to_pandas()
    if df.empty:
        log.info(f"[rice_mapper_lib] timeseries: {sl} No rows in this slice after filter.")
        return None

    if keep_only_direction is not None and "direction" in df.columns:
        df = df[df["direction"].astype(str).str.lower() == keep_only_direction.lower()]
        if df.empty:
            log.info(f"[rice_mapper_lib] timeseries: {sl} No rows after applying direction filter.")
            return None

    df["date"] = _to_datetime_mixed(df["date"], utc=True).dt.tz_convert(None)
    if {"VV", "VH"} <= set(df.columns):
        df["VVVH_linear"] = 10.0 ** ((df["VV"] - df["VH"]) / 10.0)
    num_cols = [c for c in ["VV", "VH", "VVVH_linear"] if c in df.columns]

    gkeys = ["pixel_id"] + (["direction"] if "direction" in df.columns else [])

    # 12-day median
    dispatcher = rpartial(resample_12d_median_anchor, num_cols=num_cols)
    df_12d = _gb_apply_multi(
        df, gkeys, dispatcher, logger=log, max_workers=group_workers, log_prefix=f"{sl} resample"
    )
    df_12d = df_12d.drop(columns=[c for c in df_12d.columns if c.startswith("level_")], errors="ignore")

    meta_cols = [c for c in ["row", "col", "subprov_name"] if c in df.columns]
    if meta_cols:
        meta = df.groupby(gkeys, as_index=False)[meta_cols].first()
        df_12d = df_12d.merge(meta, on=gkeys, how="left")

    # interpolate
    num_cols_12d = [c for c in df_12d.columns if c.endswith("_12d") and pd.api.types.is_numeric_dtype(df_12d[c])]
    dispatcher = rpartial(interpolate_block, num_cols_12d=num_cols_12d, max_interp_gap=max_interp_gap)
    df_12d_interp = _gb_apply_multi(
        df_12d, gkeys, dispatcher, logger=log, max_workers=group_workers, log_prefix=f"{sl} interpolate"
    )
    df_12d_interp = df_12d_interp.drop(columns=[c for c in df_12d_interp.columns if c.startswith("level_")], errors="ignore")

    # smoothing
    dispatcher = rpartial(smooth_block, base_cols=num_cols, sg_polyorder=sg_polyorder, sg_target_window=sg_target_window)
    df_sg = _gb_apply_multi(
        df_12d_interp, gkeys, dispatcher, logger=log, max_workers=group_workers, log_prefix=f"{sl} smooth"
    )
    df_sg = df_sg.drop(columns=[c for c in df_sg.columns if c.startswith("level_")], errors="ignore")

    pq.write_table(pa.Table.from_pandas(df_sg, preserve_index=False), str(out_path))
    log.info(
        f"[rice_mapper_lib] timeseries: {sl} wrote {out_path} rows={len(df_sg)} "
        f"direction_filter={keep_only_direction}"
    )
    return str(out_path)



