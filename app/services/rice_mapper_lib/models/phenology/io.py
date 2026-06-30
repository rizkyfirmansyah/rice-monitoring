from __future__ import annotations

import re
from calendar import monthrange
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import pandas as pd
import rasterio

PixelIdFilter = Optional[Union[Sequence[int], np.ndarray, set]]


def _normalize_timestamps(series: pd.Series) -> pd.Series:
    dt = pd.to_datetime(series, errors="coerce", utc=True)
    try:
        return dt.dt.tz_convert(None)
    except (TypeError, AttributeError):
        return pd.to_datetime(series, errors="coerce")


def load_rice_extent_pixel_ids(rice_extent_tif: Path) -> np.ndarray:
    """1D sorted pixel_id values where Step-3 rice extent raster equals 1."""
    with rasterio.open(rice_extent_tif) as src:
        arr = src.read(1)
        width = int(src.width)
    rice = np.isfinite(arr) & (arr == 1)
    rows, cols = np.where(rice)
    if rows.size == 0:
        return np.array([], dtype=np.int64)
    return (rows.astype(np.int64) * np.int64(width) + cols.astype(np.int64))


def _apply_pixel_filter(df: pd.DataFrame, pixel_ids: PixelIdFilter) -> pd.DataFrame:
    if pixel_ids is None or df.empty or "pixel_id" not in df.columns:
        return df
    if isinstance(pixel_ids, set):
        mask = df["pixel_id"].isin(pixel_ids)
    else:
        ids = np.asarray(list(pixel_ids), dtype=np.int64)
        if ids.size == 0:
            return df.iloc[0:0].copy()
        mask = df["pixel_id"].isin(ids)
    return df.loc[mask]


def read_s2_parquet_to_long(
    parquet_path: Path,
    value_name: str,
    *,
    band_dates: Optional[Dict[int, pd.Timestamp]] = None,
    pixel_ids: PixelIdFilter = None,
    timeline_anchor: Optional[pd.Timestamp] = None,
    timeline_step_days: int = 30,
) -> pd.DataFrame:
    """Supports long (pixel_id,date,val) and wide (pixel_id,val_b*) formats."""
    empty = pd.DataFrame(columns=["pixel_id", "date", value_name, "t_index", "grid_id"])
    p = Path(parquet_path)
    if not p.exists():
        return empty

    df = pd.read_parquet(p)
    if df.empty:
        return empty

    df = _apply_pixel_filter(df, pixel_ids)
    if df.empty:
        return empty

    grid_col = next((c for c in ("grid_id", "gridid", "grid_id_code") if c in df.columns), None)
    base_cols = ["pixel_id"]
    if grid_col:
        base_cols.append(grid_col)

    if {"pixel_id", "date", value_name}.issubset(df.columns):
        out = df[base_cols + ["date", value_name]].copy()
        out["date"] = _normalize_timestamps(out["date"])
        out = out.dropna(subset=["pixel_id", "date", value_name])
        out[value_name] = pd.to_numeric(out[value_name], errors="coerce").astype("float32")
        out["t_index"] = (out["date"].view("int64") // 10**9).astype("int64")
        if grid_col and grid_col != "grid_id":
            out = out.rename(columns={grid_col: "grid_id"})
        elif "grid_id" not in out.columns:
            out["grid_id"] = pd.NA
        return out

    band_cols = sorted([c for c in df.columns if c.startswith(f"{value_name}_b")])
    if "pixel_id" in df.columns and band_cols:
        return _wide_index_parquet_to_long(
            df,
            value_name=value_name,
            band_cols=band_cols,
            base_cols=base_cols,
            grid_col=grid_col,
            band_dates=band_dates,
            timeline_anchor=timeline_anchor,
            timeline_step_days=timeline_step_days,
        )

    raise KeyError(
        f"Unsupported format in {p}. Expected long (pixel_id,date,{value_name}) or wide {value_name}_b*"
    )


def _wide_index_parquet_to_long(
    df: pd.DataFrame,
    *,
    value_name: str,
    band_cols: List[str],
    base_cols: List[str],
    grid_col: Optional[str],
    band_dates: Optional[Dict[int, pd.Timestamp]],
    timeline_anchor: Optional[pd.Timestamp] = None,
    timeline_step_days: int = 30,
) -> pd.DataFrame:
    """
    Convert wide inference parquet to long form without materializing all pixel×band NaNs.
    Processes one band column at a time to keep peak memory low.
    """
    prefix = f"{value_name}_b"
    parts: List[pd.DataFrame] = []
    for bcol in band_cols:
        try:
            t_index = int(bcol[len(prefix) :])
        except ValueError:
            continue
        use_cols = list(base_cols) + [bcol]
        chunk = df[use_cols].dropna(subset=[bcol])
        if chunk.empty:
            continue
        chunk = chunk.rename(columns={bcol: value_name})
        chunk[value_name] = pd.to_numeric(chunk[value_name], errors="coerce").astype("float32")
        chunk = chunk.dropna(subset=[value_name])
        if chunk.empty:
            continue
        chunk["t_index"] = np.int32(t_index)
        chunk["date"] = _resolve_band_date(
            int(t_index),
            band_dates=band_dates,
            timeline_anchor=timeline_anchor,
            timeline_step_days=timeline_step_days,
        )
        if grid_col and grid_col != "grid_id":
            chunk = chunk.rename(columns={grid_col: "grid_id"})
        elif "grid_id" not in chunk.columns:
            chunk["grid_id"] = pd.NA
        parts.append(chunk[["pixel_id", "date", value_name, "t_index", "grid_id"]])

    if not parts:
        return pd.DataFrame(columns=["pixel_id", "date", value_name, "t_index", "grid_id"])
    out = pd.concat(parts, ignore_index=True)
    return out.sort_values(["pixel_id", "t_index"], kind="mergesort")


def _resolve_band_date(
    t_index: int,
    *,
    band_dates: Optional[Dict[int, pd.Timestamp]],
    timeline_anchor: Optional[pd.Timestamp],
    timeline_step_days: int,
) -> pd.Timestamp:
    """Map band index to an observation date, filling gaps from a synthetic timeline."""
    dt = pd.NaT
    if band_dates:
        dt = band_dates.get(int(t_index), pd.NaT)
    if pd.isna(dt) and timeline_anchor is not None:
        dt = timeline_anchor + pd.Timedelta(
            days=max(0, int(t_index) - 1) * max(1, int(timeline_step_days))
        )
    if pd.isna(dt):
        return pd.NaT
    return pd.Timestamp(_normalize_timestamps(pd.Series([dt])).iloc[0])


def read_s1_shards_long(
    ts_shards_dir: Path,
    *,
    pixel_ids: PixelIdFilter = None,
) -> pd.DataFrame:
    files = sorted(ts_shards_dir.glob("ts_slice_*.parquet"))
    if not files:
        return pd.DataFrame(columns=["pixel_id", "date", "vv", "vh", "vv_minus_vh", "grid_id"])

    parts = []
    for p in files:
        df_one: Optional[pd.DataFrame] = None
        try:
            df_one = pd.read_parquet(p, columns=["pixel_id", "date", "VV_sg", "VH_sg"])
            df_one = df_one.rename(columns={"VV_sg": "vv", "VH_sg": "vh"})
        except Exception:
            try:
                df_one = pd.read_parquet(p, columns=["pixel_id", "date", "VV_12d", "VH_12d"])
                df_one = df_one.rename(columns={"VV_12d": "vv", "VH_12d": "vh"})
            except Exception as e:
                raise KeyError(
                    f"S1 shard missing VV/VH columns (need VV_sg/VH_sg or VV_12d/VH_12d): {p}"
                ) from e
        df_one = _apply_pixel_filter(df_one, pixel_ids)
        if df_one is not None and not df_one.empty:
            parts.append(df_one)

    if not parts:
        return pd.DataFrame(columns=["pixel_id", "date", "vv", "vh", "vv_minus_vh", "grid_id"])

    df = pd.concat(parts, ignore_index=True)
    df = _apply_pixel_filter(df, pixel_ids)
    if df.empty or "date" not in df.columns:
        return pd.DataFrame(columns=["pixel_id", "date", "vv", "vh", "vv_minus_vh", "grid_id"])

    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["pixel_id", "date"]).copy()
    out = df[["pixel_id", "date", "vv", "vh"]].copy()
    out["vv_minus_vh"] = out["vv"] - out["vh"]
    out["grid_id"] = pd.NA
    return out.sort_values(["pixel_id", "date"])


def resolve_band_dates_from_cog(cog_path: Path) -> Dict[int, pd.Timestamp]:
    """Map 1-based band index to observation date from raster band descriptions."""
    p = Path(cog_path)
    if not p.exists():
        return {}
    out: Dict[int, pd.Timestamp] = {}
    with rasterio.open(p) as src:
        for b in range(1, src.count + 1):
            desc = (src.descriptions[b - 1] or "").strip()
            if not desc:
                continue
            ts = _parse_date_token(desc)
            if ts is not None:
                out[b] = ts
    return out


def resolve_band_dates_from_merged(
    merged_dir: Path,
    *,
    year: int,
    index: str = "NDVI",
) -> Dict[int, pd.Timestamp]:
    """Map band order to composite-window start dates from merged DOY rasters."""
    p = Path(merged_dir)
    if not p.is_dir():
        return {}

    idx_token = str(index or "NDVI").upper()
    med_files = sorted(
        fp
        for fp in p.glob(f"merged_*_{int(year)}_doy*.tif")
        if idx_token in fp.stem.upper()
        and not any(s in fp.stem for s in ("_min", "_max", "_amp"))
    )
    out: Dict[int, pd.Timestamp] = {}
    for i, med_path in enumerate(med_files, start=1):
        m = re.search(r"doy(\d{3})$", med_path.stem)
        if not m:
            continue
        doy = int(m.group(1))
        dt = date(int(year), 1, 1) + timedelta(days=doy)
        out[i] = pd.Timestamp(dt)
    return out


def _parse_date_token(text: str) -> Optional[pd.Timestamp]:
    for pat in (
        r"(20\d{2}-\d{2}-\d{2})",
        r"(20\d{2})(\d{2})(\d{2})",
        r"doy(\d{3})",
    ):
        m = re.search(pat, text)
        if not m:
            continue
        try:
            if m.lastindex == 1 and "-" in m.group(1):
                return pd.to_datetime(m.group(1))
            if m.lastindex == 3:
                return pd.to_datetime(f"{m.group(1)}-{m.group(2)}-{m.group(3)}")
            if text.lower().startswith("doy") or "doy" in text.lower():
                year_m = re.search(r"(20\d{4})", text)
                yr = int(year_m.group(1)) if year_m else date.today().year
                doy = int(m.group(1))
                return pd.Timestamp(date(yr, 1, 1) + timedelta(days=doy))
        except Exception:
            continue
    return None


def resolve_band_dates_from_s2_scenes(scenes_dir: Path, *, aoi_slug: str = "") -> Dict[int, pd.Timestamp]:
    """Map 1-based band order to acquisition dates from S2 scene NDVI filenames."""
    from app.services.sentinel_toolkit_lib.s2_optical_timeseries import (
        _collect_scene_index_files,
        parse_scene_acquisition_date,
    )

    p = Path(scenes_dir)
    if not p.exists():
        return {}
    slug = re.sub(r"[^a-z0-9]+", "_", str(aoi_slug or "").strip().lower()).strip("_")
    if slug:
        dated = _collect_scene_index_files(p, aoi_slug=slug, index_token="NDVI")
    else:
        dated = []
        for fp in sorted(p.glob("*_NDVI_30m_masked.tif")):
            dt = parse_scene_acquisition_date(fp)
            if dt is not None:
                dated.append((dt, fp))
        dated.sort(key=lambda x: x[0])
    return {i: pd.Timestamp(dt) for i, (dt, _) in enumerate(dated, start=1)}


def resolve_optical_band_dates(
    *,
    optical_sensor: str,
    ndvi_cog_path: Path,
    hls_merged_dir: Optional[Path] = None,
    data_year: Optional[int] = None,
    s2_scenes_dir: Optional[Path] = None,
    aoi_slug: str = "",
) -> Dict[int, pd.Timestamp]:
    """Resolve band-index → date map for NDVI/LSWI wide parquets."""
    sensor = str(optical_sensor or "HLS").strip().lower()
    if sensor in {"sentinel-2", "s2"}:
        band_dates = resolve_band_dates_from_cog(ndvi_cog_path)
        if band_dates:
            return band_dates
        if s2_scenes_dir:
            return resolve_band_dates_from_s2_scenes(s2_scenes_dir, aoi_slug=aoi_slug)
        return {}

    band_dates = resolve_band_dates_from_cog(ndvi_cog_path)
    if not band_dates and hls_merged_dir and data_year:
        band_dates = resolve_band_dates_from_merged(Path(hls_merged_dir), year=int(data_year), index="NDVI")
    return band_dates


def read_pairs_index(pairs_csv: Path) -> pd.DataFrame:
    """Load S1 VV/VH pair index for scene provenance."""
    p = Path(pairs_csv)
    if not p.exists():
        return pd.DataFrame(
            columns=["pair_key", "date", "vv_path", "vh_path", "scene_id", "source_sensor"]
        )
    df = pd.read_csv(p)
    if df.empty:
        return pd.DataFrame(
            columns=["pair_key", "date", "vv_path", "vh_path", "scene_id", "source_sensor"]
        )
    out = df.copy()
    if "pair_key" not in out.columns:
        out["pair_key"] = out.index.astype(str)
    out["date"] = pd.to_datetime(out.get("date"), errors="coerce")
    out["scene_id"] = out["pair_key"].astype(str)
    out["source_sensor"] = "Sentinel-1"
    return out


def max_date_in_df(df: Optional[pd.DataFrame]) -> Optional[pd.Timestamp]:
    if df is None or df.empty or "date" not in df.columns:
        return None
    dt = pd.to_datetime(df["date"], errors="coerce")
    if dt.empty:
        return None
    one_max = dt.max()
    return None if pd.isna(one_max) else one_max


def composite_window_bounds(
    obs_date: pd.Timestamp, composite_days: int
) -> Tuple[pd.Timestamp, pd.Timestamp]:
    """Return [start, end] for the composite bucket containing obs_date."""
    if pd.isna(obs_date):
        return pd.NaT, pd.NaT
    day_num = int(obs_date.normalize().timestamp() // 86400)
    bucket_start = (day_num // composite_days) * composite_days
    start = pd.to_datetime(bucket_start, unit="D", origin="unix")
    end = start + pd.Timedelta(days=composite_days - 1)
    return start, end
