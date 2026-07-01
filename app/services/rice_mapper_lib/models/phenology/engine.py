from __future__ import annotations

import gc
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd
import rasterio

from .classifier import PhenologyThresholds, classify_phenology
from .features import build_composite_features, build_temporal_features
from .io import (
    load_rice_extent_pixel_ids,
    max_date_in_df,
    read_s1_shards_long,
    read_s2_parquet_to_long,
    resolve_optical_band_dates,
)
from .profiles import build_phenology_profiles
from .provenance import build_image_provenance, build_observation_provenance_link
from .trajectory import build_phenology_timeseries_gpkg


def run_phenology_engine(
    *,
    step3_rice_extent_tif: str | Path,
    s1_ts_shards_dir: str | Path,
    s2_ndvi_parquet: str | Path,
    s2_lswi_parquet: str | Path,
    out_dir: str | Path,
    aoi_slug: str = "Tabanan",
    composite_days: int = 30,
    composite_agg: str = "median",
    thresholds: Optional[PhenologyThresholds] = None,
    template_tif: Optional[str | Path] = None,
    pairs_index_csv: Optional[str | Path] = None,
    hls_merged_dir: Optional[str | Path] = None,
    ndvi_cog_path: Optional[str | Path] = None,
    data_year: Optional[int] = None,
    use_xgboost: bool = True,
    retrain_xgb: bool = False,
    optical_source: str = "auto",
    optical_sensor: Optional[str] = None,
    s2_scenes_dir: Optional[str | Path] = None,
    logger: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Time-series aware phenology engine.

    Pipeline:
      1. Load NDVI / LSWI / S1 observations (preserve dates + sensors)
      2. Build phenology_profiles.parquet
      3. Engineer temporal features
      4. XGBoost classification with probability + temporal attribution
      5. Write explainable outputs, trajectory GPKG, provenance tables
      6. Emit backward-compatible classification GeoTIFF
    """
    log = logger
    step3_rice_extent_tif = Path(step3_rice_extent_tif)
    s1_ts_shards_dir = Path(s1_ts_shards_dir)
    s2_ndvi_parquet = Path(s2_ndvi_parquet)
    s2_lswi_parquet = Path(s2_lswi_parquet)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if not step3_rice_extent_tif.exists():
        raise FileNotFoundError(f"Step-3 rice extent GeoTIFF not found: {step3_rice_extent_tif}")

    thr = thresholds or PhenologyThresholds()
    comp_days = max(1, int(composite_days))
    comp_agg = str(composite_agg or "median").strip().lower() or "median"
    tpl_path = Path(template_tif) if template_tif else step3_rice_extent_tif

    if log:
        log.info(
            "Starting time-series phenology engine aoi=%s composite_days=%s agg=%s xgb=%s",
            aoi_slug,
            comp_days,
            comp_agg,
            use_xgboost,
        )

    from ..optical_source import resolve_optical_source_mode, resolve_optical_stack_paths
    from ..paths import RiceMapperPaths

    data_base = Path(step3_rice_extent_tif).resolve().parents[2]
    paths = RiceMapperPaths(base_dir=str(data_base), aoi_names=[aoi_slug])
    phenology_data_year = int(data_year or datetime.utcnow().year)
    optical_mode = resolve_optical_source_mode(optical_source)
    if optical_sensor:
        sensor_label = str(optical_sensor)
        ndvi_cog_resolved = Path(ndvi_cog_path) if ndvi_cog_path else paths.valid_values_ndvi_cog(year=phenology_data_year)
        lswi_cog_resolved = paths.valid_values_lswi_cog(year=phenology_data_year)
    else:
        ndvi_cog_resolved, lswi_cog_resolved, sensor_label = resolve_optical_stack_paths(
            paths, year=phenology_data_year, optical_source=optical_mode
        )
        if not ndvi_cog_path:
            ndvi_cog_path = ndvi_cog_resolved
    s2_scenes = Path(s2_scenes_dir) if s2_scenes_dir else paths.s2_scenes_dir(phenology_data_year)

    band_dates: Dict[int, pd.Timestamp] = resolve_optical_band_dates(
        optical_sensor=sensor_label,
        ndvi_cog_path=Path(ndvi_cog_path),
        hls_merged_dir=Path(hls_merged_dir) if hls_merged_dir else None,
        data_year=phenology_data_year,
        s2_scenes_dir=s2_scenes if s2_scenes.is_dir() else None,
        aoi_slug=str(aoi_slug),
    )
    timeline_anchor: pd.Timestamp = pd.Timestamp(f"{phenology_data_year}-01-01")
    if not band_dates:
        if log:
            log.warning(
                "No optical band dates resolved (cog=%s merged=%s); "
                "using synthetic timeline anchor=%s step_days=%s",
                ndvi_cog_path,
                hls_merged_dir,
                timeline_anchor.date(),
                comp_days,
            )
    elif log:
        sample = sorted(band_dates.items())[:3]
        log.info(
            "Resolved optical band dates: count=%s sample=%s (gaps use anchor=%s)",
            len(band_dates),
            [(int(k), str(v.date())) for k, v in sample],
            timeline_anchor.date(),
        )

    rice_pixel_ids = load_rice_extent_pixel_ids(step3_rice_extent_tif)
    if log:
        log.info(
            "Phenology rice-extent filter: pixels=%s (from %s)",
            len(rice_pixel_ids),
            step3_rice_extent_tif,
        )
    if rice_pixel_ids.size == 0:
        raise ValueError(
            f"No rice pixels (value==1) in Step-3 extent raster: {step3_rice_extent_tif}"
        )

    latest_candidates: list[pd.Timestamp] = []

    t0 = time.perf_counter()
    ndvi_long = read_s2_parquet_to_long(
        s2_ndvi_parquet,
        "ndvi",
        band_dates=band_dates or None,
        pixel_ids=rice_pixel_ids,
        timeline_anchor=timeline_anchor,
        timeline_step_days=comp_days,
    )
    ndvi_max = max_date_in_df(ndvi_long)
    if ndvi_max is not None:
        latest_candidates.append(ndvi_max)
    if log:
        ndvi_nat = int(ndvi_long["date"].isna().sum()) if not ndvi_long.empty and "date" in ndvi_long.columns else 0
        ndvi_min = ndvi_max_d = None
        if not ndvi_long.empty and "date" in ndvi_long.columns:
            valid = pd.to_datetime(ndvi_long["date"], errors="coerce").dropna()
            if not valid.empty:
                ndvi_min, ndvi_max_d = valid.min(), valid.max()
        log.info(
            "Loaded NDVI: rows=%s nat_dates=%s date_range=%s..%s elapsed=%.2fs",
            len(ndvi_long),
            ndvi_nat,
            ndvi_min.date() if ndvi_min is not None else None,
            ndvi_max_d.date() if ndvi_max_d is not None else None,
            time.perf_counter() - t0,
        )

    t0 = time.perf_counter()
    lswi_long = read_s2_parquet_to_long(
        s2_lswi_parquet,
        "lswi",
        band_dates=band_dates or None,
        pixel_ids=rice_pixel_ids,
        timeline_anchor=timeline_anchor,
        timeline_step_days=comp_days,
    )
    lswi_max = max_date_in_df(lswi_long)
    if lswi_max is not None:
        latest_candidates.append(lswi_max)
    if log:
        log.info("Loaded LSWI: rows=%s elapsed=%.2fs", len(lswi_long), time.perf_counter() - t0)

    t0 = time.perf_counter()
    s1_long = read_s1_shards_long(s1_ts_shards_dir, pixel_ids=rice_pixel_ids)
    s1_max = max_date_in_df(s1_long)
    if s1_max is not None:
        latest_candidates.append(s1_max)
    if log:
        log.info("Loaded S1: rows=%s elapsed=%.2fs", len(s1_long), time.perf_counter() - t0)

    latest_yyyymm = (
        max(latest_candidates).strftime("%Y%m")
        if latest_candidates
        else datetime.utcnow().strftime("%Y%m")
    )

    prefix = f"{aoi_slug}_phenology_s1s2_{comp_days}d_{latest_yyyymm}"
    out_profiles = paths.phenology_aoi_output("phenology_profiles.parquet", out_dir=out_dir)
    out_temporal_features = out_dir / f"{prefix}_temporal_features.parquet"
    out_classification = out_dir / f"{prefix}_classification.parquet"
    out_features = out_dir / f"{prefix}_features.parquet"
    out_phenology_tif = out_dir / f"{prefix}.tif"
    out_timeseries_gpkg = paths.phenology_aoi_output("phenology_timeseries.gpkg", out_dir=out_dir)
    out_image_provenance = paths.phenology_aoi_output("image_provenance.parquet", out_dir=out_dir)
    out_obs_provenance = out_dir / f"{prefix}_observation_provenance.parquet"
    model_path = out_dir / f"{aoi_slug}_phenology_xgb.joblib"

    profiles = build_phenology_profiles(
        ndvi_long=ndvi_long,
        lswi_long=lswi_long,
        s1_long=s1_long,
        composite_days=comp_days,
        composite_agg=comp_agg,
        optical_sensor=sensor_label,
        timeline_anchor=timeline_anchor,
        timeline_step_days=comp_days,
        logger=log,
    )
    if profiles.empty:
        raise ValueError(
            "Phenology profiles are empty after loading sensor time series. "
            f"ndvi_rows={len(ndvi_long)} lswi_rows={len(lswi_long)} s1_rows={len(s1_long)} "
            f"band_dates={len(band_dates)} rice_pixels={len(rice_pixel_ids)}"
        )
    if log:
        log.info(
            "Profile value coverage: ndvi=%s lswi=%s vv=%s vh=%s",
            int(profiles["ndvi"].notna().sum()) if "ndvi" in profiles.columns else 0,
            int(profiles["lswi"].notna().sum()) if "lswi" in profiles.columns else 0,
            int(profiles["vv"].notna().sum()) if "vv" in profiles.columns else 0,
            int(profiles["vh"].notna().sum()) if "vh" in profiles.columns else 0,
        )
        if "observation_date" in profiles.columns:
            for sensor_label in sorted(profiles["source_sensor"].dropna().unique()):
                sub = profiles[profiles["source_sensor"] == sensor_label]
                if sub.empty:
                    continue
                dmin = pd.to_datetime(sub["observation_date"], errors="coerce").min()
                dmax = pd.to_datetime(sub["observation_date"], errors="coerce").max()
                log.info(
                    "Profile dates sensor=%s rows=%s range=%s..%s",
                    sensor_label,
                    len(sub),
                    dmin.date() if pd.notna(dmin) else None,
                    dmax.date() if pd.notna(dmax) else None,
                )
    profiles.to_parquet(out_profiles, index=False)
    if log:
        log.info("Saved phenology profiles: %s", out_profiles)

    del ndvi_long, lswi_long, s1_long
    gc.collect()

    temporal_features = build_temporal_features(profiles, logger=log)
    temporal_features.to_parquet(out_temporal_features, index=False)

    composite_summary = build_composite_features(profiles, composite_days=comp_days, composite_agg=comp_agg)

    classification = classify_phenology(
        temporal_features=temporal_features,
        profiles=profiles,
        composite_summary=composite_summary,
        thresholds=thr,
        model_path=model_path,
        use_xgboost=use_xgboost,
        retrain_xgb=retrain_xgb,
        logger=log,
    )
    if log:
        stage_counts = (
            classification["phenology_stage"].value_counts(dropna=False).sort_index()
            if not classification.empty and "phenology_stage" in classification.columns
            else pd.Series(dtype=int)
        )
        log.info(
            "Phenology classification: pixels=%s stages=%s",
            len(classification),
            {int(k): int(v) for k, v in stage_counts.items()},
        )
        if classification.empty or int((classification["phenology_stage"] > 0).sum()) == 0:
            log.warning(
                "No rice pixels received phenology stage > 0; raster/GPKG outputs will be empty"
            )

    # Rich features parquet (temporal + classification)
    features = temporal_features.merge(classification, on="pixel_id", how="left")
    features.to_parquet(out_features, index=False)
    classification.to_parquet(out_classification, index=False)

    image_provenance = build_image_provenance(
        profiles=profiles,
        pairs_index_csv=Path(pairs_index_csv) if pairs_index_csv else Path(""),
        hls_merged_dir=Path(hls_merged_dir) if hls_merged_dir and sensor_label == "HLS" else None,
        s2_scenes_dir=s2_scenes if s2_scenes.is_dir() else None,
        data_year=phenology_data_year,
        composite_days=comp_days,
        logger=log,
    )
    image_provenance.to_parquet(out_image_provenance, index=False)

    obs_provenance = build_observation_provenance_link(
        profiles=profiles,
        classification=classification,
        image_provenance=image_provenance,
    )
    obs_provenance.to_parquet(out_obs_provenance, index=False)

    build_phenology_timeseries_gpkg(
        profiles=profiles,
        classification=classification,
        template_tif=tpl_path,
        out_gpkg=out_timeseries_gpkg,
        thresholds=thr,
        logger=log,
    )

    class_counts = _write_phenology_raster(
        step3_rice_extent_tif=step3_rice_extent_tif,
        classification=classification,
        out_phenology_tif=out_phenology_tif,
    )

    if log:
        log.info(
            "Phenology engine completed aoi=%s tif=%s profiles=%s gpkg=%s",
            aoi_slug,
            out_phenology_tif,
            out_profiles,
            out_timeseries_gpkg,
        )

    return {
        "aoi_slug": str(aoi_slug),
        "step3_rice_extent_tif": str(step3_rice_extent_tif),
        "s1_ts_shards_dir": str(s1_ts_shards_dir),
        "s2_ndvi_parquet": str(s2_ndvi_parquet),
        "s2_lswi_parquet": str(s2_lswi_parquet),
        "composite_days": int(comp_days),
        "composite_agg": str(comp_agg),
        "out_phenology_tif": str(out_phenology_tif),
        "out_phenology_features": str(out_features),
        "out_phenology_profiles": str(out_profiles),
        "out_temporal_features": str(out_temporal_features),
        "out_classification": str(out_classification),
        "out_timeseries_gpkg": str(out_timeseries_gpkg),
        "out_image_provenance": str(out_image_provenance),
        "out_observation_provenance": str(out_obs_provenance),
        "out_phenology_model": str(model_path),
        "out_combined_rule_tif": str(out_phenology_tif),
        "out_combined_rule_hybrid_tif": str(out_phenology_tif),
        "out_combined_rule_features": str(out_features),
        "class_counts_hybrid": class_counts,
        "optical_sensor": sensor_label,
        "optical_source": optical_mode,
        "engine": "time_series_v2",
    }


def _write_phenology_raster(
    *,
    step3_rice_extent_tif: Path,
    classification: pd.DataFrame,
    out_phenology_tif: Path,
) -> Dict[int, int]:
    with rasterio.open(step3_rice_extent_tif) as src:
        step3_arr = src.read(1)
        out_profile = src.profile.copy()
        h, w = src.height, src.width

    pheno_combined = np.zeros((h, w), dtype=np.uint8)
    valid_feat = classification[classification["phenology_stage"] > 0].copy()
    if not valid_feat.empty:
        pid = valid_feat["pixel_id"].to_numpy(dtype=np.int64)
        rows = pid // np.int64(w)
        cols = pid % np.int64(w)
        stage_vals = valid_feat["phenology_stage"].to_numpy(dtype=np.uint8)
        ok = (rows >= 0) & (rows < h) & (cols >= 0) & (cols < w)
        pheno_combined[rows[ok], cols[ok]] = stage_vals[ok]

    step3_rice = np.isfinite(step3_arr) & (step3_arr == 1)
    pheno_masked = np.where(step3_rice, pheno_combined, 0).astype(np.uint8)

    out_profile.update({"count": 1, "dtype": rasterio.uint8, "compress": "lzw", "nodata": 0})
    with rasterio.open(out_phenology_tif, "w", **out_profile) as dst:
        dst.write(pheno_masked, 1)

    return {int(k): int(v) for k, v in zip(*np.unique(pheno_masked, return_counts=True))}
