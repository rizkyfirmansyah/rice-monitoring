# !/usr/bin/env python3
import os
import re
import argparse
from pathlib import Path
import numpy as np
import rasterio
from rasterio.io import MemoryFile
from rasterio.merge import merge
from rasterio.crs import CRS
from rasterio.warp import calculate_default_transform, reproject, Resampling

# =========================
# Helpers
# =========================
def decode_hls_qa(qa_array):
    # HLS Fmask bits: 0=cirrus,1=cloud,2=adjacent,3=shadow,4=snow,5=water
    cirrus   = (qa_array & 0b00000001) > 0
    cloud    = (qa_array & 0b00000010) > 0
    adjacent = (qa_array & 0b00000100) > 0
    shadow   = (qa_array & 0b00001000) > 0
    snow     = (qa_array & 0b00010000) > 0
    water    = (qa_array & 0b00100000) > 0
    return ~(cloud | shadow | adjacent | cirrus | snow | water)

def qa_path_for(band_path):
    return re.sub(r'\.B\d{2}\.tif$', '.Fmask.tif', band_path)

# =========================
# CLI
# =========================
def parse_args():
    p = argparse.ArgumentParser(description="Mosaic HLS L30 tiles by band & date.")
    p.add_argument("band", help="Band code (e.g., B02, B03, B04, SAA, SZA)")
    p.add_argument("date_doy", help="Target date as doy, e.g., 202001")
    # p.add_argument("--metadata", default="metadata/metadata_L30_with_fraction.csv",
    #                help="Path to metadata CSV")
    p.add_argument("--dst-epsg", type=int, default=32750,
                   help="Destination EPSG (default 32750 = UTM 50S, Bali)")
    p.add_argument("--dst-res", type=float, default=30.0,
                   help="Output pixel size in meters (L30 native 30 m)")
    # p.add_argument("--min-fraction", type=float, default=0.05,
    #                help="Minimum fractional coverage to include a tile")
    p.add_argument("--sensor", type=str, default="L30", choices=['S30', 'L30'])
    p.add_argument("--workdir", default=os.environ.get("WORKDIR") or os.environ.get("BALI_BASE_DIR") or "/app/data",
                   help="Root directory containing sensor/date folders (default: $WORKDIR or $BALI_BASE_DIR or /app/data)")
    p.add_argument("--outdir-root", default="mosaics_L30",
                   help="Root output directory (creates per-year subdir)")
    p.add_argument("--skip-if-exists", action="store_true",
                   help="Skip writing if output mosaic already exists")
    p.add_argument("--reproject-threads", type=int, default=2,
                   help="Threads per reproject call")
    return p.parse_args()

# =========================
# Main
# =========================
def main():
    args = parse_args()
    dst_crs = CRS.from_epsg(args.dst_epsg)
    dst_res = (args.dst_res, args.dst_res)

    # # === Load metadata and filter ===
    # md = pd.read_csv(args.metadata)
    # md["fileDateTime"] = pd.to_datetime(md["fileDateTime"])
    # md["fileDate"] = md["fileDateTime"].dt.date
    # target_date = pd.to_datetime(args.date_iso).date()
    sensor = args.sensor
    workdir = args.workdir
    target = list(Path(workdir, sensor, args.date_doy).glob(
        f"*{args.band}*.tif"
    ))
    # target = md[
    #     (md.get("sensor", "L30") == "L30") &
    #     (md["band"] == args.band) &
    #     (md["fileDate"] == target_date) &
    #     (md["fraction"] > args.min_fraction)
    # ].copy()

    # if target.empty:
    #     print(f"No valid L30 tiles for {args.band} {args.date_iso} with >{args.min_fraction*100:.0f}% coverage")
    #     return

    non_reflectance_bands = {"SAA", "SZA", "VAA", "VZA"}
    is_angular_band = args.band in non_reflectance_bands

    memfiles = []
    memory_datasets = []
    first_profile = None

    for row in target:
        band_path = str(row)
        qa_path   = qa_path_for(band_path)

        if not os.path.exists(band_path):
            print(f"Missing band file: {band_path}")
            continue
        if (not is_angular_band) and (not os.path.exists(qa_path)):
            print(f"Missing QA file: {qa_path}")
            continue

        try:
            with rasterio.open(band_path) as bsrc:
                band_arr = bsrc.read(1).astype(np.float32) * bsrc.scales[0] + bsrc.offsets[0]

                if not is_angular_band:
                    with rasterio.open(qa_path) as qsrc:
                        qa_arr = qsrc.read(1)
                    good = decode_hls_qa(qa_arr)
                    band_arr[~good] = np.nan

                # --- Reproject to common CRS/grid ---
                dst_transform, dst_width, dst_height = calculate_default_transform(
                    bsrc.crs, dst_crs, bsrc.width, bsrc.height, *bsrc.bounds,
                    resolution=dst_res
                )

                dst_arr = np.full((dst_height, dst_width), np.nan, dtype=np.float32)

                reproject(
                    source=band_arr,
                    destination=dst_arr,
                    src_transform=bsrc.transform,
                    src_crs=bsrc.crs,
                    dst_transform=dst_transform,
                    dst_crs=dst_crs,
                    resampling=Resampling.nearest,
                    src_nodata=np.nan,
                    dst_nodata=np.nan,
                    num_threads=args.reproject_threads
                )

                profile = bsrc.profile.copy()
                profile.update(
                    driver="GTiff",
                    crs=dst_crs,
                    transform=dst_transform,
                    width=dst_width,
                    height=dst_height,
                    dtype=rasterio.float32,
                    count=1,
                    nodata=np.nan,
                    compress="lzw",
                    tiled=True,
                    blockxsize=256,
                    blockysize=256
                )

                mf = MemoryFile()
                ds = mf.open(**profile)
                ds.write(dst_arr, 1)

                memfiles.append(mf)
                memory_datasets.append(ds)

                if first_profile is None:
                    first_profile = profile.copy()

        except Exception as e:
            print(f"Error processing {band_path}: {e}")
            continue

    # if not memory_datasets:
    #     print(f"No usable data for {args.band} {args.date_iso}")
    #     return

    # === Mosaic ===
    mosaic, out_trans = merge(memory_datasets, resampling=Resampling.nearest, nodata=np.nan)

    first_profile.update({
        "height": mosaic.shape[1],
        "width":  mosaic.shape[2],
        "transform": out_trans,
        "count": 1,  # crs already == dst_crs
    })

    # === Output name ===
    first_name = os.path.basename(target[0])
    parts = first_name.split(".")
    clean_parts = []
    for p in parts:
        if re.match(r"^T\d{2}[A-Z]{3}$", p):
            continue
        if re.match(r"^\d{7}T\d{6}$", p):
            p = p[:7]
        clean_parts.append(p)
    out_name = ".".join(clean_parts)

    year = int(args.date_doy[:4])
    out_dir = os.path.join(args.outdir_root, f"{year}")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, out_name)

    if args.skip_if_exists and os.path.exists(out_path):
        print(f"Skipping existing mosaic: {out_path}")
    else:
        tmp_path = out_path + ".part"
        if os.path.exists(tmp_path):
            try: os.remove(tmp_path)
            except OSError: pass
        with rasterio.open(tmp_path, "w", **first_profile) as dst:
            dst.write(mosaic[0], 1)
        os.replace(tmp_path, out_path)
        print(f"Saved mosaic: {out_path}")

    for ds in memory_datasets: ds.close()
    for mf in memfiles: mf.close()

if __name__ == "__main__":
    main()

