#!/usr/bin/env python3
"""
Diagnostic script to trace where data is lost in the rice inference pipeline.

Compatible with the five-root data layout:
  data/{boundaries,intermediary,results,reference,logs}
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.dataset as ds
import rasterio

AOI = "Gianyar"


def _resolve_bali_base_dir() -> Path:
    """
    Prefer BALI_BASE_DIR / DATA_BASE_DIR (Docker: /app/data).
    Fall back to ./data or <repo>/data when running on the host.
    """
    raw = (os.environ.get("BALI_BASE_DIR") or os.environ.get("DATA_BASE_DIR") or "").strip()
    if raw:
        p = Path(raw).expanduser()
        return p if p.is_absolute() else (Path.cwd() / p).resolve()

    cwd_data = (Path.cwd() / "data").resolve()
    if cwd_data.exists():
        return cwd_data

    repo_data = (Path(__file__).resolve().parent / "data").resolve()
    if repo_data.exists():
        return repo_data

    return cwd_data


BALI_BASE_DIR = _resolve_bali_base_dir()
RESULTS_DIR = BALI_BASE_DIR / "results"
REFERENCE_DIR = BALI_BASE_DIR / "reference"
INTERMEDIARY_DIR = BALI_BASE_DIR / "intermediary"

print("=" * 80)
print(f"Diagnosing inference pipeline for AOI: {AOI}")
print(f"BALI_BASE_DIR: {BALI_BASE_DIR}")
print(
    "Layout roots: "
    f"results={'✓' if RESULTS_DIR.exists() else '✗'} "
    f"reference={'✓' if REFERENCE_DIR.exists() else '✗'} "
    f"intermediary={'✓' if INTERMEDIARY_DIR.exists() else '✗'}"
)
print("=" * 80)

# Step 0: Reference assets used by inference (moved off results/ in the five-root layout)
print("\n0. Checking reference assets (model / district fractions)...")
model_candidates = [
    REFERENCE_DIR / "model" / "xgb_rice_model.joblib",
    REFERENCE_DIR / "models_v4" / f"xgb_rice_model_{AOI}.joblib",
    RESULTS_DIR / "model" / "xgb_rice_model.joblib",  # legacy
    RESULTS_DIR / "models_v4" / f"xgb_rice_model_{AOI}.joblib",  # legacy
]
found_model = next((p for p in model_candidates if p.exists()), None)
if found_model:
    print(f"   ✓ Model found: {found_model}")
else:
    print("   ✗ No XGB model found under reference/model or reference/models_v4 (or legacy results/)")

for name in ("district_rice_frac_IND_4.json", "district_rice_frac_IND_3.json"):
    modern = REFERENCE_DIR / name
    legacy = RESULTS_DIR / name
    if modern.exists():
        print(f"   ✓ {name}: {modern}")
    elif legacy.exists():
        print(f"   ✓ {name} (legacy): {legacy}")
    else:
        print(f"   ✗ {name} not found under reference/ (or legacy results/)")

# Step 1: Check S1 pixels dataset
print("\n1. Checking S1 pixels dataset...")
pixels_ds = RESULTS_DIR / f"s1_pixels_{AOI}_ds"
if pixels_ds.exists():
    try:
        dataset = ds.dataset(str(pixels_ds), format="parquet")
        schema = dataset.schema
        print(f"   ✓ Dataset exists: {pixels_ds}")
        print(f"   Columns: {schema.names}")

        # Count total rows
        table = dataset.to_table()
        total_rows = len(table)
        print(f"   Total rows: {total_rows:,}")

        # Count unique pixel_ids
        if "pixel_id" in schema.names:
            pid_col = table["pixel_id"].combine_chunks()
            unique_pids = len(set(pid_col.to_pylist()))
            print(f"   Unique pixel_ids: {unique_pids:,}")
        else:
            print("   ✗ WARNING: No 'pixel_id' column found!")
    except Exception as e:
        print(f"   ✗ Error reading dataset: {e}")
else:
    print(f"   ✗ Dataset not found: {pixels_ds}")

# Step 2: Check slice files
print("\n2. Checking ID slice files...")
slice_dir = RESULTS_DIR / f"id_slices_{AOI}"
if slice_dir.exists():
    slice_files = sorted(slice_dir.glob("slice_*.parquet"))
    print(f"   ✓ Slice directory exists: {slice_dir}")
    print(f"   Found {len(slice_files)} slice files")
    if slice_files:
        # Check first slice
        first_slice = slice_files[0]
        df_slice = pd.read_parquet(first_slice)
        print(f"   First slice ({first_slice.name}): {len(df_slice)} pixel_ids")
        if len(df_slice) > 0:
            print(f"   Sample pixel_ids: {df_slice['pixel_id'].head().tolist()}")
else:
    print(f"   ✗ Slice directory not found: {slice_dir}")

# Step 3: Check timeseries shards
print("\n3. Checking timeseries shards...")
ts_dir = RESULTS_DIR / f"{AOI}_ts_12d_sg_shards"
if ts_dir.exists():
    ts_files = sorted(ts_dir.glob("ts_slice_*.parquet"))
    print(f"   ✓ Timeseries directory exists: {ts_dir}")
    print(f"   Found {len(ts_files)} timeseries shard files")
    if ts_files:
        # Check first shard
        first_ts = ts_files[0]
        df_ts = pd.read_parquet(first_ts)
        print(f"   First shard ({first_ts.name}): {len(df_ts)} rows")
        if len(df_ts) > 0:
            print(f"   Columns: {list(df_ts.columns)}")
            if "pixel_id" in df_ts.columns:
                unique_pids = df_ts["pixel_id"].nunique()
                print(f"   Unique pixel_ids in shard: {unique_pids}")
            if "VV_sg" in df_ts.columns:
                print(
                    f"   VV_sg stats: min={df_ts['VV_sg'].min():.3f}, "
                    f"max={df_ts['VV_sg'].max():.3f}, mean={df_ts['VV_sg'].mean():.3f}"
                )
else:
    print(f"   ✗ Timeseries directory not found: {ts_dir}")

# Step 4: Check inference shards
print("\n4. Checking inference shards...")
infer_dir = RESULTS_DIR / f"{AOI}_infer_shards"
if infer_dir.exists():
    infer_files = sorted(infer_dir.glob("infer_slice_*.parquet"))
    print(f"   ✓ Inference directory exists: {infer_dir}")
    print(f"   Found {len(infer_files)} inference shard files")
    if infer_files:
        # Check first shard
        first_infer = infer_files[0]
        df_infer = pd.read_parquet(first_infer)
        print(f"   First shard ({first_infer.name}): {len(df_infer)} rows")
        if len(df_infer) > 0:
            print(f"   Columns: {list(df_infer.columns)}")
            if "pred" in df_infer.columns:
                pred_counts = df_infer["pred"].value_counts()
                print(f"   Prediction value counts:\n{pred_counts}")
                print(f"   Class 0 (non-rice): {(df_infer['pred'] == 0).sum()}")
                print(f"   Class 1 (rice): {(df_infer['pred'] == 1).sum()}")
            if "prob" in df_infer.columns:
                print(
                    f"   Probability stats: min={df_infer['prob'].min():.3f}, "
                    f"max={df_infer['prob'].max():.3f}, mean={df_infer['prob'].mean():.3f}"
                )
            if "row" in df_infer.columns and "col" in df_infer.columns:
                print(f"   Row range: {df_infer['row'].min()} to {df_infer['row'].max()}")
                print(f"   Col range: {df_infer['col'].min()} to {df_infer['col'].max()}")
        else:
            print("   ✗ WARNING: Inference shard is EMPTY!")
else:
    print(f"   ✗ Inference directory not found: {infer_dir}")

# Step 5: Check final GeoTIFFs
print("\n5. Checking final inference GeoTIFFs...")
inference_dir = RESULTS_DIR / "inference"
class_tif = inference_dir / f"{AOI}_class_xgb.tif"
prob_tif = inference_dir / f"{AOI}_prob_xgb.tif"

if class_tif.exists():
    with rasterio.open(str(class_tif)) as src:
        arr = src.read(1)
        print(f"   ✓ Class GeoTIFF exists: {class_tif}")
        print(f"   Shape: {arr.shape}")
        unique_vals = np.unique(arr)
        print(f"   Unique values: {unique_vals}")

        # Count pixels by class
        nodata_count = (arr == 255).sum()
        class0_count = (arr == 0).sum()
        class1_count = (arr == 1).sum()
        total_pixels = arr.size

        print(f"   Total pixels: {total_pixels:,}")
        print(f"   Nodata (255): {nodata_count:,} ({100 * nodata_count / total_pixels:.2f}%)")
        print(f"   Class 0 (non-rice): {class0_count:,} ({100 * class0_count / total_pixels:.2f}%)")
        print(f"   Class 1 (rice): {class1_count:,} ({100 * class1_count / total_pixels:.2f}%)")

        if class0_count == 0 and class1_count == 0:
            print("   ✗ WARNING: No data in either class 0 or 1!")
else:
    print(f"   ✗ Class GeoTIFF not found: {class_tif}")

if prob_tif.exists():
    with rasterio.open(str(prob_tif)) as src:
        arr = src.read(1)
        print(f"   ✓ Probability GeoTIFF exists: {prob_tif}")
        valid_mask = np.isfinite(arr)
        valid_count = valid_mask.sum()
        print(f"   Valid (non-NaN) pixels: {valid_count:,}")
        if valid_count > 0:
            print(f"   Probability range: {np.nanmin(arr):.3f} to {np.nanmax(arr):.3f}")
            print(f"   Mean probability: {np.nanmean(arr):.3f}")
else:
    print(f"   ✗ Probability GeoTIFF not found: {prob_tif}")

print("\n" + "=" * 80)
print("Diagnosis complete!")
print("=" * 80)
