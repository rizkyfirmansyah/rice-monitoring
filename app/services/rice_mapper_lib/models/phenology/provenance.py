from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from .io import composite_window_bounds, read_pairs_index


def build_image_provenance(
    *,
    profiles: pd.DataFrame,
    pairs_index_csv: Path,
    hls_merged_dir: Optional[Path] = None,
    s2_scenes_dir: Optional[Path] = None,
    data_year: Optional[int] = None,
    composite_days: int = 30,
    logger: Optional[Any] = None,
) -> pd.DataFrame:
    """
    Metadata table linking phenology observations to contributing imagery.
    Enables reverse tracing: phenology class → imagery → acquisition date.
    """
    rows: List[Dict[str, Any]] = []

    s1_pairs = read_pairs_index(pairs_index_csv)
    for _, pair in s1_pairs.iterrows():
        obs_date = pd.to_datetime(pair.get("date"), errors="coerce")
        win_start, win_end = composite_window_bounds(obs_date, composite_days)
        rows.append(
            {
                "scene_id": str(pair.get("scene_id", pair.get("pair_key", ""))),
                "source_sensor": "Sentinel-1",
                "acquisition_date": obs_date,
                "composite_window_start": win_start,
                "composite_window_end": win_end,
                "vv_path": str(pair.get("vv_path", "")),
                "vh_path": str(pair.get("vh_path", "")),
                "index_name": None,
            }
        )

    if hls_merged_dir and data_year:
        merged_dir = Path(hls_merged_dir)
        for index in ("NDVI", "LSWI"):
            pattern = f"merged_{index}_{int(data_year)}_doy*.tif"
            for p in sorted(merged_dir.glob(pattern)):
                if any(s in p.stem for s in ("_min", "_max", "_amp")):
                    continue
                doy_part = p.stem.split("doy")[-1]
                try:
                    doy = int(doy_part)
                    obs_date = pd.Timestamp(f"{int(data_year)}-01-01") + pd.Timedelta(days=doy - 1)
                except Exception:
                    obs_date = pd.NaT
                win_start, win_end = composite_window_bounds(obs_date, composite_days)
                rows.append(
                    {
                        "scene_id": p.stem,
                        "source_sensor": "HLS",
                        "acquisition_date": obs_date,
                        "composite_window_start": win_start,
                        "composite_window_end": win_end,
                        "vv_path": None,
                        "vh_path": None,
                        "index_name": index,
                        "raster_path": str(p),
                    }
                )

    if s2_scenes_dir and Path(s2_scenes_dir).is_dir():
        from app.services.sentinel_toolkit_lib.s2_optical_timeseries import parse_scene_acquisition_date

        scenes_root = Path(s2_scenes_dir)
        for meta_path in sorted(scenes_root.glob("*_metadata.json")):
            scene_id = meta_path.name.replace("_metadata.json", "")
            ndvi_glob = list(scenes_root.glob(f"{scene_id}_*_NDVI_30m_masked.tif"))
            ndvi_path = str(ndvi_glob[0]) if ndvi_glob else None
            obs_date = pd.NaT
            try:
                import json

                meta = json.loads(meta_path.read_text())
                if meta.get("acquisition_date"):
                    obs_date = pd.to_datetime(meta["acquisition_date"], errors="coerce")
            except Exception:
                obs_date = pd.NaT
            if pd.isna(obs_date) and ndvi_glob:
                dt = parse_scene_acquisition_date(ndvi_glob[0])
                obs_date = pd.Timestamp(dt) if dt else pd.NaT
            win_start, win_end = composite_window_bounds(obs_date, composite_days)
            rows.append(
                {
                    "scene_id": scene_id,
                    "source_sensor": "Sentinel-2",
                    "acquisition_date": obs_date,
                    "composite_window_start": win_start,
                    "composite_window_end": win_end,
                    "vv_path": None,
                    "vh_path": None,
                    "index_name": "NDVI+LSWI",
                    "raster_path": ndvi_path,
                }
            )

    prov = pd.DataFrame(rows)
    if prov.empty:
        prov = pd.DataFrame(
            columns=[
                "scene_id",
                "source_sensor",
                "acquisition_date",
                "composite_window_start",
                "composite_window_end",
                "vv_path",
                "vh_path",
                "index_name",
                "raster_path",
            ]
        )
    if logger:
        logger.info("Built image provenance: scenes=%s", len(prov))
    return prov


def build_observation_provenance_link(
    *,
    profiles: pd.DataFrame,
    classification: pd.DataFrame,
    image_provenance: pd.DataFrame,
) -> pd.DataFrame:
    """
    Per-pixel link table: phenology class → contributing scene IDs and dates.
    """
    if profiles.empty or classification.empty:
        return pd.DataFrame(
            columns=[
                "pixel_id",
                "class_name",
                "observation_date",
                "source_sensor",
                "scene_id",
                "acquisition_date",
            ]
        )

    cls = classification[classification["phenology_stage"] > 0][["pixel_id", "class_name"]]
    merged = profiles.merge(cls, on="pixel_id", how="inner")
    if merged.empty:
        return pd.DataFrame(
            columns=[
                "pixel_id",
                "class_name",
                "observation_date",
                "source_sensor",
                "scene_id",
                "acquisition_date",
            ]
        )

    prov = image_provenance.copy()
    if prov.empty:
        merged["scene_id"] = None
        merged["acquisition_date"] = merged["observation_date"]
        return merged[
            [
                "pixel_id",
                "class_name",
                "observation_date",
                "source_sensor",
                "scene_id",
                "acquisition_date",
            ]
        ]

    links: List[Dict[str, Any]] = []
    sensor_scenes = {
        str(sensor): grp for sensor, grp in prov.groupby("source_sensor", dropna=False)
    }

    for _, row in merged.iterrows():
        sensor = str(row.get("source_sensor", ""))
        obs_date = pd.to_datetime(row.get("observation_date"), errors="coerce")
        scene_id = None
        acq_date = obs_date

        for src in sensor.split("+"):
            src = src.strip()
            if not src:
                continue
            scenes = sensor_scenes.get(src)
            if scenes is None or scenes.empty:
                continue
            if pd.notna(obs_date):
                match = scenes[
                    (scenes["composite_window_start"] <= obs_date)
                    & (scenes["composite_window_end"] >= obs_date)
                ]
                if match.empty:
                    match = scenes.iloc[[0]]
            else:
                match = scenes.iloc[[0]]
            scene_id = str(match.iloc[0].get("scene_id", ""))
            acq_date = match.iloc[0].get("acquisition_date", obs_date)
            break

        links.append(
            {
                "pixel_id": int(row["pixel_id"]),
                "class_name": str(row.get("class_name", "")),
                "observation_date": obs_date,
                "source_sensor": sensor,
                "scene_id": scene_id,
                "acquisition_date": acq_date,
            }
        )

    return pd.DataFrame(links)
