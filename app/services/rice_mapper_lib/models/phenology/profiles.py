from __future__ import annotations

from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from .io import composite_window_bounds


def build_phenology_profiles(
    *,
    ndvi_long: pd.DataFrame,
    lswi_long: pd.DataFrame,
    s1_long: pd.DataFrame,
    composite_days: int,
    composite_agg: str = "median",
    optical_sensor: str = "HLS",
    timeline_anchor: Optional[pd.Timestamp] = None,
    timeline_step_days: Optional[int] = None,
    logger: Optional[Any] = None,
) -> pd.DataFrame:
    """
    Merge NDVI, LSWI, and S1 observations into a unified long-form profile table.
    Each row is one pixel × observation date × source sensor.
    """
    frames: List[pd.DataFrame] = []

    optical_label = str(optical_sensor or "HLS")
    for sensor, df_long, val_col in (
        (optical_label, ndvi_long, "ndvi"),
        (optical_label, lswi_long, "lswi"),
        ("Sentinel-1", s1_long, None),
    ):
        if df_long is None or df_long.empty:
            continue
        part = _sensor_profiles(
            df_long,
            value_col=val_col,
            source_sensor=sensor,
            composite_days=composite_days,
            composite_agg=composite_agg,
            timeline_anchor=timeline_anchor,
            timeline_step_days=timeline_step_days or composite_days,
            logger=logger,
        )
        if logger:
            logger.info(
                "Phenology profile stream %s: input_rows=%s output_rows=%s",
                sensor,
                len(df_long),
                len(part),
            )
        if not part.empty:
            frames.append(part)

    if not frames:
        return _empty_profiles()

    profiles = pd.concat(frames, ignore_index=True)
    profiles = _merge_profiles_by_pixel_date(profiles)
    profiles = profiles.sort_values(["pixel_id", "observation_date", "source_sensor"]).reset_index(
        drop=True
    )
    if logger:
        logger.info(
            "Built phenology profiles: rows=%s pixels=%s",
            len(profiles),
            profiles["pixel_id"].nunique(),
        )
    return profiles


def _empty_profiles() -> pd.DataFrame:
    return pd.DataFrame(
        columns=[
            "pixel_id",
            "grid_id",
            "observation_date",
            "ndvi",
            "lswi",
            "vv",
            "vh",
            "vv_vh_ratio",
            "month",
            "year",
            "source_sensor",
            "composite_window_start",
            "composite_window_end",
            "t_index",
        ]
    )


def _sensor_profiles(
    df_long: pd.DataFrame,
    *,
    value_col: Optional[str],
    source_sensor: str,
    composite_days: int,
    composite_agg: str,
    timeline_anchor: Optional[pd.Timestamp] = None,
    timeline_step_days: int = 30,
    logger: Optional[Any] = None,
) -> pd.DataFrame:
    if value_col:
        cols = ["pixel_id", "date", value_col]
        if "grid_id" in df_long.columns:
            cols.append("grid_id")
        if "t_index" in df_long.columns:
            cols.append("t_index")
        work = df_long[cols].copy()
        work = work.rename(columns={"date": "observation_date", value_col: value_col})
    else:
        cols = ["pixel_id", "date", "vv", "vh"]
        if "vv_minus_vh" in df_long.columns:
            cols.append("vv_minus_vh")
        if "grid_id" in df_long.columns:
            cols.append("grid_id")
        work = df_long[cols].copy()
        work = work.rename(columns={"date": "observation_date"})

    work["observation_date"] = _normalize_timestamps(work["observation_date"])
    work = _fill_missing_observation_dates(
        work,
        timeline_anchor=timeline_anchor,
        timeline_step_days=timeline_step_days,
    )
    work = work.dropna(subset=["pixel_id"])
    if work.empty:
        return _empty_profiles()

    # Composite within sensor stream when multiple obs fall in same window.
    value_cols = [c for c in ("ndvi", "lswi", "vv", "vh", "vv_minus_vh") if c in work.columns]
    for col in value_cols:
        work[col] = pd.to_numeric(work[col], errors="coerce")
    comp = _composite_sensor_observations(
        work,
        value_cols=value_cols,
        composite_days=composite_days,
        agg=composite_agg,
        timeline_anchor=timeline_anchor,
        timeline_step_days=timeline_step_days,
    )
    if comp.empty and logger:
        logger.warning(
            "Phenology composite produced 0 rows for sensor=%s (input_rows=%s value_cols=%s)",
            source_sensor,
            len(work),
            value_cols,
        )

    comp["source_sensor"] = source_sensor
    comp["month"] = comp["observation_date"].dt.month.astype("Int64")
    comp["year"] = comp["observation_date"].dt.year.astype("Int64")

    if "vv" in comp.columns and "vh" in comp.columns:
        comp["vv_vh_ratio"] = np.where(
            comp["vh"].notna() & (comp["vh"] != 0),
            comp["vv"] / comp["vh"],
            np.nan,
        )
    else:
        comp["vv_vh_ratio"] = np.nan

    for col in ("ndvi", "lswi", "vv", "vh", "vv_vh_ratio"):
        if col not in comp.columns:
            comp[col] = np.nan

    if "grid_id" not in comp.columns:
        comp["grid_id"] = pd.NA

    starts, ends = [], []
    for dt in comp["observation_date"]:
        s, e = composite_window_bounds(dt, composite_days)
        starts.append(s)
        ends.append(e)
    comp["composite_window_start"] = starts
    comp["composite_window_end"] = ends

    out_cols = [
        "pixel_id",
        "grid_id",
        "observation_date",
        "ndvi",
        "lswi",
        "vv",
        "vh",
        "vv_vh_ratio",
        "month",
        "year",
        "source_sensor",
        "composite_window_start",
        "composite_window_end",
        "t_index",
    ]
    for col in out_cols:
        if col not in comp.columns:
            comp[col] = pd.NA
    return comp[out_cols]


def _normalize_timestamps(series: pd.Series) -> pd.Series:
    dt = pd.to_datetime(series, errors="coerce", utc=True)
    try:
        dt = dt.dt.tz_convert(None)
    except (TypeError, AttributeError):
        dt = pd.to_datetime(series, errors="coerce")
    return dt


def _fill_missing_observation_dates(
    df: pd.DataFrame,
    *,
    timeline_anchor: Optional[pd.Timestamp],
    timeline_step_days: int,
) -> pd.DataFrame:
    """Assign calendar dates from band index when the optical date column is missing."""
    out = df.copy()
    if timeline_anchor is None or "t_index" not in out.columns:
        return out

    step = max(1, int(timeline_step_days))
    anchor = pd.Timestamp(timeline_anchor)
    missing = out["observation_date"].isna()
    epochish = out["observation_date"].notna() & (out["observation_date"] < pd.Timestamp("1990-01-01"))
    fill_mask = missing | epochish
    if not fill_mask.any():
        return out

    ti = pd.to_numeric(out.loc[fill_mask, "t_index"], errors="coerce")
    out.loc[fill_mask, "observation_date"] = anchor + pd.to_timedelta((ti - 1) * step, unit="D")
    return out


def _composite_sensor_observations(
    df: pd.DataFrame,
    *,
    value_cols: List[str],
    composite_days: int,
    agg: str,
    timeline_anchor: Optional[pd.Timestamp] = None,
    timeline_step_days: int = 30,
) -> pd.DataFrame:
    out = df.copy()
    out["observation_date"] = _normalize_timestamps(out["observation_date"])
    out = _fill_missing_observation_dates(
        out,
        timeline_anchor=timeline_anchor,
        timeline_step_days=timeline_step_days,
    )

    dated = out[out["observation_date"].notna()].copy()
    if dated.empty:
        return pd.DataFrame(columns=list(df.columns))

    epoch = pd.Timestamp("1970-01-01")
    day_num = (dated["observation_date"] - epoch).dt.days
    bucket_days = (day_num // composite_days) * composite_days
    dated["period_start"] = epoch + pd.to_timedelta(bucket_days, unit="D")
    out = dated.drop(columns=["observation_date"], errors="ignore")

    group_cols = ["pixel_id", "period_start"]
    if "grid_id" in out.columns and out["grid_id"].notna().any():
        group_cols.append("grid_id")

    if not value_cols:
        return pd.DataFrame(columns=list(df.columns))

    gb = out.groupby(group_cols, as_index=False, dropna=False)[value_cols]
    if agg == "mean":
        comp = gb.mean(numeric_only=True)
    elif agg == "min":
        comp = gb.min(numeric_only=True)
    elif agg == "max":
        comp = gb.max(numeric_only=True)
    else:
        comp = gb.median(numeric_only=True)

    if "t_index" not in comp.columns and "t_index" in out.columns:
        last_t = out.sort_values("t_index").groupby(group_cols, as_index=False, dropna=False).tail(1)
        comp = comp.merge(
            last_t[group_cols + ["t_index"]],
            on=group_cols,
            how="left",
        )

    comp = comp.rename(columns={"period_start": "observation_date"})
    comp["observation_date"] = pd.to_datetime(comp["observation_date"], errors="coerce")
    return comp


def _merge_profiles_by_pixel_date(profiles: pd.DataFrame) -> pd.DataFrame:
    """Coalesce NDVI/LSWI/S1 into one row per pixel × observation_date."""
    key = ["pixel_id", "observation_date"]
    value_cols = ["ndvi", "lswi", "vv", "vh", "vv_vh_ratio"]

    sensors = (
        profiles.groupby(key, as_index=False)["source_sensor"]
        .agg(lambda s: "+".join(sorted({str(x) for x in s.dropna()})))
        .rename(columns={"source_sensor": "source_sensor_joined"})
    )

    agg: Dict[str, str] = {}
    for col in value_cols:
        if col in profiles.columns:
            agg[col] = "max"
    for col in ("grid_id", "t_index", "month", "year", "composite_window_start", "composite_window_end"):
        if col in profiles.columns:
            agg[col] = "first"

    merged = profiles.groupby(key, as_index=False).agg(agg)
    merged = merged.merge(sensors, on=key, how="left")
    merged["source_sensor"] = merged["source_sensor_joined"].fillna("")
    merged = merged.drop(columns=["source_sensor_joined"])

    for col in value_cols:
        if col not in merged.columns:
            merged[col] = np.nan

    need_ratio = (
        merged["vv_vh_ratio"].isna()
        & merged["vv"].notna()
        & merged["vh"].notna()
        & (merged["vh"] != 0)
    )
    merged.loc[need_ratio, "vv_vh_ratio"] = merged.loc[need_ratio, "vv"] / merged.loc[need_ratio, "vh"]
    return merged
