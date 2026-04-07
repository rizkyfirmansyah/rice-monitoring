from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import rasterio
import logging
from scipy.ndimage import binary_erosion

from .paths import RiceMapperPaths
from .training_data import prepare_training_data_rasters, TrainingDataConfig
from app.services import config_store

std_logger = logging.getLogger(__name__)


_KEY_REGEX = re.compile(r"^(?P<stem>.*?)(?:_VV|_VH)?\.tif$", re.IGNORECASE)
_DATE_REGEX = re.compile(r".*?_(\d{8})T\d{6}_", re.IGNORECASE)


def _normalize_pair_key(name: str) -> str:
    m = _KEY_REGEX.match(Path(str(name)).name)
    return m.group("stem") if m else Path(str(name)).stem


def _ensure_same_grid(src_a: rasterio.io.DatasetReader, src_b: rasterio.io.DatasetReader) -> None:
    assert src_a.crs == src_b.crs, "CRS mismatch"
    assert src_a.transform == src_b.transform, "Transform mismatch"
    assert src_a.width == src_b.width and src_a.height == src_b.height, "Dimensions mismatch"


def _read_band(path: Path, band: int = 1) -> Tuple[np.ndarray, Any]:
    with rasterio.open(path) as src:
        return src.read(int(band)), src.nodata


def _sample_singleband(path: Path, rows: np.ndarray, cols: np.ndarray) -> Tuple[np.ndarray, rasterio.io.DatasetReader]:
    with rasterio.open(path) as src:
        arr = src.read(1, masked=True).astype("float32")
        vals = arr[rows, cols].filled(np.nan).astype("float32")
        return vals, src


def _build_direction_map(job_csvs: Sequence[Path], file_col: str, dir_col: str, logger: Optional[Any] = None) -> Dict[str, str]:
    log = logger or std_logger
    frames: List[pd.DataFrame] = []
    for p in job_csvs:
        if not p.exists():
            log.warning(f"[rice_mapper_lib] build_s1_training: job CSV not found: {p}")
            continue
        try:
            frames.append(pd.read_csv(p))
        except Exception as e:
            log.warning(f"[rice_mapper_lib] build_s1_training: failed to read {p}: {e}")
    if not frames:
        log.warning(
            "[rice_mapper_lib] build_s1_training: no job summary CSV loaded; "
            "pair direction defaults to 'descending' (matches run_pairs / typical S1 stack)."
        )
        return {}

    jobs = pd.concat(frames, ignore_index=True)
    if file_col not in jobs.columns or dir_col not in jobs.columns:
        log.warning(
            f"[rice_mapper_lib] build_s1_training: missing columns in job summary; expected {file_col}/{dir_col}. "
            "pair direction defaults to 'descending'."
        )
        return {}

    jobs = jobs[[file_col, dir_col]].dropna()
    jobs["pair_key"] = jobs[file_col].astype(str).map(_normalize_pair_key)
    jobs["direction"] = jobs[dir_col].astype(str).str.strip().str.lower()
    jobs["direction"] = jobs["direction"].replace(
        {"asc": "ascending", "desc": "descending", "ascending": "ascending", "descending": "descending"}
    )
    jobs = jobs.dropna(subset=["pair_key", "direction"]).drop_duplicates(subset=["pair_key"])
    return dict(zip(jobs["pair_key"], jobs["direction"]))


def _make_pairs(vv_dir: Path, vh_dir: Path) -> List[Tuple[str, pd.Timestamp, Path, Path]]:
    vv_files = sorted(vv_dir.glob("*.tif"))
    vh_files = sorted(vh_dir.glob("*.tif"))
    if not vv_files or not vh_files:
        raise FileNotFoundError(f"No VV/VH tif files found in {vv_dir} or {vh_dir}")

    vv_map = {_normalize_pair_key(p.name): p for p in vv_files}
    vh_map = {_normalize_pair_key(p.name): p for p in vh_files}
    common = sorted(set(vv_map) & set(vh_map))
    if not common:
        raise RuntimeError("No VV/VH matched pairs found; check filename pattern and directories.")

    out: List[Tuple[str, pd.Timestamp, Path, Path]] = []
    for key in common:
        vv_path = vv_map[key]
        vh_path = vh_map[key]
        m = _DATE_REGEX.match(vv_path.name)
        dt = pd.to_datetime(m.group(1), format="%Y%m%d") if m else pd.NaT
        out.append((key, dt, vv_path, vh_path))
    out.sort(key=lambda x: (pd.Timestamp.min if pd.isna(x[1]) else x[1], x[0]))
    return out


def _make_pairs_from_csv(pairs_csv: Path) -> List[Tuple[str, pd.Timestamp, Path, Path]]:
    if not pairs_csv.exists():
        return []
    df = pd.read_csv(pairs_csv)
    req = {"vv_path", "vh_path"}
    if not req.issubset(set(df.columns)):
        return []
    out: List[Tuple[str, pd.Timestamp, Path, Path]] = []
    for _, r in df.iterrows():
        vv = Path(str(r.get("vv_path", "")))
        vh = Path(str(r.get("vh_path", "")))
        if not vv.exists() or not vh.exists():
            continue
        key = str(r.get("pair_key") or _normalize_pair_key(vv.name))
        dt_raw = r.get("date")
        dt = pd.to_datetime(dt_raw, errors="coerce")
        if pd.isna(dt):
            m = _DATE_REGEX.match(vv.name)
            dt = pd.to_datetime(m.group(1), format="%Y%m%d") if m else pd.NaT
        out.append((key, dt, vv, vh))
    out.sort(key=lambda x: (pd.Timestamp.min if pd.isna(x[1]) else x[1], x[0]))
    return out


def _load_existing_s1_dataset(dataset_dir: Path) -> pd.DataFrame:
    if not dataset_dir.exists():
        return pd.DataFrame()
    try:
        # pandas can read parquet datasets (directory partition layout) via pyarrow engine.
        return pd.read_parquet(dataset_dir)
    except Exception:
        return pd.DataFrame()


def _labels_from_raster(
    *,
    raster_path: Path,
    season: int,
    src_id: int,
    erode_pixels: int,
    default_nodata_int: int,
) -> pd.DataFrame:
    with rasterio.open(raster_path) as src:
        cls = src.read(1)
        cls_nd = src.nodata
        gid = src.read(2) if src.count >= 2 else None
        H, W = src.height, src.width

    cls_nd = default_nodata_int if cls_nd is None else cls_nd
    cls_ok = np.isfinite(cls) & (cls != cls_nd) & ((cls == 0) | (cls == 1))

    if gid is not None:
        gid_ok = np.isfinite(gid) & (gid > 0)
        labeled = cls_ok & gid_ok
    else:
        labeled = cls_ok

    if int(erode_pixels) > 0:
        for _ in range(int(erode_pixels)):
            labeled = binary_erosion(labeled, structure=np.ones((3, 3)), border_value=0)

    rows, cols = np.where(labeled)
    if rows.size == 0:
        return pd.DataFrame(columns=["pixel_id", "class", "grid_id_code", "plot_uid", "season", "src_id"])

    pixel_id = (rows * W + cols).astype("int64")
    labels = cls[rows, cols].astype("int8")
    if gid is not None:
        grid_ids = gid[rows, cols].astype("int32")
    else:
        # Fallback if GRID_ID band is missing.
        grid_ids = pixel_id.astype("int32")
    plot_uid = (int(src_id) * 1_000_000 + grid_ids).astype("int64")
    return pd.DataFrame(
        {
            "pixel_id": pixel_id,
            "class": labels,
            "grid_id_code": grid_ids,
            "plot_uid": plot_uid,
            "season": np.int16(season),
            "src_id": np.int16(src_id),
        }
    )


@dataclass(frozen=True)
class BuildS1TrainingConfig:
    paths: RiceMapperPaths
    aoi_files: Optional[List[str]] = None
    vv_dir: Optional[str] = None
    vh_dir: Optional[str] = None
    job_csvs: Optional[List[str]] = None
    out_parquet: Optional[str] = None
    preview_csv: Optional[str] = None
    preview_n: int = 10000
    include_diff: bool = True
    erode_pixels: int = 1
    default_nodata_int: int = 255
    job_file_col: str = "filename"
    job_dir_col: str = "direction"
    auto_build_training_rasters_if_missing: bool = True
    pairs_csv: Optional[str] = None
    existing_s1_dataset_dir: Optional[str] = None


def build_s1_training_data(*, cfg: BuildS1TrainingConfig, logger: Optional[Any] = None) -> Dict[str, Any]:
    """
    Build per-pixel Sentinel-1 VV/VH time-series training table from labeled AOI rasters.

    Output default: data/s1_pixels_by_gridid.parquet
    """
    log = logger or std_logger
    paths = cfg.paths
    paths.ensure_dirs()

    data_dir = paths.data_dir
    meta_dir = paths.base / "metadata"
    s1_dir = Path(config_store.get_str("BALI_S1_DIR", str(paths.base / "S1A" / "2024_utm_grid_template")))
    vv_dir = Path(cfg.vv_dir) if cfg.vv_dir else Path(config_store.get_str("BALI_VV_DIR", str(s1_dir / "VV")))
    vh_dir = Path(cfg.vh_dir) if cfg.vh_dir else Path(config_store.get_str("BALI_VH_DIR", str(s1_dir / "VH")))

    auto_build_training_rasters = bool(
        cfg.auto_build_training_rasters_if_missing
        and config_store.get_bool("AUTO_BUILD_TRAINING_RASTERS_IF_MISSING", True)
    )

    if cfg.aoi_files:
        aoi_paths = [Path(p) for p in cfg.aoi_files if str(p).strip()]
    else:
        env_aoi_files = config_store.get_str("BALI_AOI_FILES", "")
        if env_aoi_files.strip():
            aoi_paths = [Path(p.strip()) for p in env_aoi_files.split(",") if p.strip()]
        else:
            # Prefer boundaries (reference env), then fallback to legacy data paths.
            aoi_paths = [
                Path(config_store.get_str("BALI_LABEL_SEASON1_TIF", str(paths.season1_training_tif))),
                Path(config_store.get_str("BALI_LABEL_SEASON2_TIF", str(paths.season2_training_tif))),
            ]
            if not aoi_paths[0].exists() and (data_dir / "1st_season_10m.tif").exists():
                aoi_paths[0] = data_dir / "1st_season_10m.tif"
            if not aoi_paths[1].exists() and (data_dir / "2nd_season_10m.tif").exists():
                aoi_paths[1] = data_dir / "2nd_season_10m.tif"

    # Build training rasters from shapefiles if needed (main_training_data.py equivalent).
    missing_aoi = [p for p in aoi_paths if not p.exists()]
    training_raster_build = None
    if missing_aoi and auto_build_training_rasters:
        log.info(
            "[rice_mapper_lib] build_s1_training: training label rasters missing; "
            "building from season shapefiles."
        )
        training_raster_build = prepare_training_data_rasters(
            cfg=TrainingDataConfig(paths=paths),
            logger=log,
        )
        # Refresh with canonical outputs after build
        aoi_paths = [
            Path(config_store.get_str("BALI_LABEL_SEASON1_TIF", str(paths.season1_training_tif))),
            Path(config_store.get_str("BALI_LABEL_SEASON2_TIF", str(paths.season2_training_tif))),
        ]

    aoi_files: List[Dict[str, Any]]
    if len(aoi_paths) >= 2:
        aoi_files = [
            {"path": aoi_paths[0], "class_band": 1, "gridid_band": 2, "season": 1},
            {"path": aoi_paths[1], "class_band": 1, "gridid_band": 2, "season": 2},
        ]
    else:
        aoi_files = [{"path": p, "class_band": 1, "gridid_band": 2, "season": i + 1} for i, p in enumerate(aoi_paths)]

    if cfg.job_csvs:
        job_csvs = [Path(p) for p in cfg.job_csvs if str(p).strip()]
    else:
        job_csvs = [Path(config_store.get_str("BALI_JOB_SUMMARY", str(meta_dir / "job_summary_2024.csv")))]

    out_parquet = Path(cfg.out_parquet) if cfg.out_parquet else (data_dir / "s1_pixels_by_gridid.parquet")
    preview_csv = Path(cfg.preview_csv) if cfg.preview_csv else (data_dir / "s1_pixels_by_gridid_preview.csv")
    out_parquet.parent.mkdir(parents=True, exist_ok=True)
    preview_csv.parent.mkdir(parents=True, exist_ok=True)

    direction_map = _build_direction_map(
        job_csvs=job_csvs,
        file_col=cfg.job_file_col or config_store.get_str("BALI_JOB_FILE_COL", "filename"),
        dir_col=cfg.job_dir_col or config_store.get_str("BALI_JOB_DIR_COL", "direction"),
        logger=log,
    )
    if cfg.pairs_csv:
        pairs_csv = Path(cfg.pairs_csv)
    else:
        env_pairs = config_store.get_str("BALI_PAIRS_CSV", "")
        if env_pairs.strip():
            pairs_csv = Path(env_pairs)
        else:
            pairs_csv = paths.pairs_index_csv
            if not pairs_csv.exists():
                legacy_pairs = paths.results_dir / "pairs_index.csv"
                if legacy_pairs.exists():
                    pairs_csv = legacy_pairs
    source_mode = "pairs_sampling"
    try:
        pairs = _make_pairs(vv_dir, vh_dir)
    except Exception:
        # Server flow fallback: use previously generated pairs_index_<AOI>.csv (or legacy pairs_index.csv)
        # with absolute vv/vh paths.
        pairs = _make_pairs_from_csv(pairs_csv)
        if not pairs:
            source_mode = "existing_dataset_join"
            pairs = []

    all_frames: List[pd.DataFrame] = []
    if source_mode == "existing_dataset_join":
        ds_dir = (
            Path(cfg.existing_s1_dataset_dir)
            if cfg.existing_s1_dataset_dir
            else Path(config_store.get_str("BALI_PIXELS_DATASET", str(paths.results_dir / f"s1_pixels_{paths.aoi_slug}_ds")))
        )
        base = _load_existing_s1_dataset(ds_dir)
        if base.empty:
            raise FileNotFoundError(
                f"No VV/VH tif files found in {vv_dir} or {vh_dir}, no usable pairs in {pairs_csv}, "
                f"and existing S1 dataset is missing/empty at {ds_dir}."
            )
        if "pixel_id" not in base.columns:
            raise RuntimeError(f"Existing dataset {ds_dir} missing required column: pixel_id")

        # Join season labels to existing S1 per-date rows.
        for src_id, aoi in enumerate(aoi_files, start=1):
            aoi_path = Path(aoi["path"])
            if not aoi_path.exists():
                raise FileNotFoundError(f"AOI raster not found: {aoi_path}")
            season = int(aoi.get("season", src_id))
            lbl = _labels_from_raster(
                raster_path=aoi_path,
                season=season,
                src_id=src_id,
                erode_pixels=int(cfg.erode_pixels),
                default_nodata_int=int(cfg.default_nodata_int),
            )
            if lbl.empty:
                continue
            m = base.merge(lbl, on="pixel_id", how="inner")
            if m.empty:
                continue
            m["aoi_name"] = aoi_path.name
            all_frames.append(m)

        if not all_frames:
            raise RuntimeError(
                "Could not construct S1 training data from existing dataset + label rasters (no overlapping labeled pixels)."
            )

    grid_checked = False
    if source_mode == "pairs_sampling":
        for src_id, aoi in enumerate(aoi_files, start=1):
            aoi_path = Path(aoi["path"])
            if not aoi_path.exists():
                raise FileNotFoundError(f"AOI raster not found: {aoi_path}")
            class_band = int(aoi.get("class_band", 1))
            gridid_band = int(aoi.get("gridid_band", 2))
            season = int(aoi.get("season", src_id))

            cls, cls_nd = _read_band(aoi_path, class_band)
            gid, gid_nd = _read_band(aoi_path, gridid_band)
            cls_nd = cfg.default_nodata_int if cls_nd is None else cls_nd
            gid_nd = -2147483648 if gid_nd is None else gid_nd

            labeled = (cls != cls_nd) & ((cls == 0) | (cls == 1)) & (gid != gid_nd)
            if int(cfg.erode_pixels) > 0:
                for _ in range(int(cfg.erode_pixels)):
                    labeled = binary_erosion(labeled, structure=np.ones((3, 3)), border_value=0)

            rows, cols = np.where(labeled)
            if rows.size == 0:
                log.warning(f"[rice_mapper_lib] build_s1_training: no labeled pixels in {aoi_path.name}; skipping.")
                continue

            H, W = cls.shape
            pixel_id = (rows * W + cols).astype("int64")
            labels = cls[rows, cols].astype("int8")
            grid_ids = gid[rows, cols].astype("int32")
            plot_uid = (src_id * 1_000_000 + grid_ids).astype("int64")

            recs: List[pd.DataFrame] = []
            for key, dt, vv_path, vh_path in pairs:
                vv_vals, vv_src = _sample_singleband(vv_path, rows, cols)
                vh_vals, vh_src = _sample_singleband(vh_path, rows, cols)
                if not grid_checked:
                    _ensure_same_grid(vv_src, vh_src)
                    with rasterio.open(aoi_path) as aoi_src:
                        _ensure_same_grid(vv_src, aoi_src)
                    grid_checked = True

                rec: Dict[str, Any] = {
                    "src_id": np.int16(src_id),
                    "season": np.int16(season),
                    "aoi_name": aoi_path.name,
                    "grid_id_code": grid_ids,
                    "plot_uid": plot_uid,
                    "row": rows.astype("int32"),
                    "col": cols.astype("int32"),
                    "pixel_id": pixel_id,
                    "date": dt if not pd.isna(dt) else pd.NaT,
                    "VV": vv_vals,
                    "VH": vh_vals,
                    "class": labels,
                    "pair_key": key,
                    "direction": direction_map.get(key, "descending"),
                }
                if cfg.include_diff:
                    rec["VV_minus_VH"] = vv_vals - vh_vals
                recs.append(pd.DataFrame(rec))

            if recs:
                all_frames.append(pd.concat(recs, ignore_index=True))

    if not all_frames:
        raise RuntimeError("No S1 training data assembled. Check AOI files and VV/VH folders.")

    data = pd.concat(all_frames, ignore_index=True).sort_values(["pixel_id", "date", "pair_key"])
    # Normalize date representation to avoid mixed parser issues downstream.
    if "date" in data.columns:
        data["date"] = pd.to_datetime(data["date"], errors="coerce").dt.normalize()
    for col in ("VV", "VH", "VV_minus_VH"):
        if col in data.columns:
            data[col] = data[col].astype("float32")
            data.loc[np.isclose(data[col], 0.0), col] = np.nan

    data.to_parquet(out_parquet, index=False)
    data.head(int(cfg.preview_n)).to_csv(preview_csv, index=False)
    log.info(
        f"[rice_mapper_lib] build_s1_training: wrote {out_parquet} rows={len(data)} "
        f"unique_pixels={data['pixel_id'].nunique()} unique_plots={data['plot_uid'].nunique()}"
    )

    out = {
        "output_parquet": str(out_parquet),
        "preview_csv": str(preview_csv),
        "rows": int(len(data)),
        "unique_pixels": int(data["pixel_id"].nunique()),
        "unique_plots": int(data["plot_uid"].nunique()),
        "pairs": int(len(pairs)),
        "aoi_files": [str(d["path"]) for d in aoi_files],
        "vv_dir": str(vv_dir),
        "vh_dir": str(vh_dir),
        "pairs_csv": str(pairs_csv),
        "source_mode": source_mode,
    }
    if training_raster_build is not None:
        out["training_raster_build"] = training_raster_build
    return out

