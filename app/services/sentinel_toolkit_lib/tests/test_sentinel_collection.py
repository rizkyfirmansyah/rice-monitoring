import logging
import os
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from timeit import default_timer
from typing import List, Tuple

import click
import geopandas as gpd
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import yaml
from shapely.geometry import Polygon

# sys.path.append("../../sentinel_toolkit")
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from app.services.sentinel_toolkit_lib.build_catalog import get_data_collection, get_SARA_collection
from app.services.sentinel_toolkit_lib.common import convert_to_COG, fetch_file
from app.services.sentinel_toolkit_lib.pre_processing import process_with_snap
from app.services.sentinel_toolkit_lib.validate_cloud_optimized_geotiff import validate

logging.basicConfig(level=logging.INFO)


def delete_file(filename: str):
    """_summary_

    Args:
        filename (str): _description_
    """
    if Path(filename).exists():
        os.remove(filename)


def split_bounds_to_tiles(
    min_loc: Tuple[float], max_loc: Tuple[float], nx: int, ny: int
) -> List[Polygon]:
    """_summary_

    Args:
        min_loc (Tuple[float]): _description_
        max_loc (Tuple[float]): _description_
        nx (int): _description_
        ny (int): _description_

    Returns:
        List[Polygon]: _description_
    """
    (xmin, ymin) = min_loc
    (xmax, ymax) = max_loc

    wide = (xmax - xmin) / nx
    length = (ymax - ymin) / ny
    cols = list(np.arange(xmin, xmax + wide, wide))
    rows = list(np.arange(ymin, ymax + length, length))

    polygons = []
    for x in cols[:-1]:
        for y in rows[:-1]:
            polygons.append(
                Polygon(
                    [(x, y), (x + wide, y), (x + wide, y + length), (x, y + length)]
                )
            )
    return polygons


def prep_with_snap(
    rc: gpd.GeoDataFrame, bounds: List[List[float]], outdir: str, nworkers: int = 1
):
    outfiles = []
    with ProcessPoolExecutor(max_workers=nworkers) as executor:
        logging.info(f"Processing {len(rc)} files")
        process_futures = {}
        for item in rc.iterrows():
            filename = item[1]["filename"]
            filepath = item[1]["fullPath"]
            direction = item[1]["direction"]

            processed_file = filename.replace(".zip", ".tif")
            if Path(outdir, processed_file).exists():
                outfiles.append(str(Path(outdir, processed_file)))

                errors, _ = validate(str(Path(outdir, processed_file).absolute()))
                if errors:
                    convert_to_COG(str(Path(outdir, processed_file).absolute()))

            else:
                future = executor.submit(
                    process_with_snap,
                    str(Path(outdir, filename)),
                    str(Path(outdir, processed_file)),
                    GEO_BOUNDS=bounds,
                    direction=direction,
                )
                process_futures[future] = filename

        for future in as_completed(process_futures):
            filename = process_futures[future]
            response = future.result()

            if response != 0:
                logging.info(f"Processing with SNAP GPT failed for {filename}")
            else:
                logging.info(f"Finished processing: {filename}")
                logging.info(f"Deleting file: {filename}")
                delete_file(str(Path(outdir, filename).absolute()))
                outfiles.append(str(Path(outdir, processed_file)))
        logging.info(f"Finished processing {len(rc)} files")
    rc["processed_files"] = outfiles
    return rc


def fetcher(
    rc: gpd.GeoDataFrame, bounds: List[List[float]], outdir: str, nworkers: int = 1
) -> gpd.GeoDataFrame:
    """_summary_

    Args:
        rc (gpd.GeoDataFrame): _description_
        bounds (List[List[float]]): _description_
        outdir (str): _description_

    Returns:
        gpd.GeoDataFrame: _description_
    """
    with ThreadPoolExecutor(max_workers=2) as executor:
        logging.info(f"Downloading {len(rc)} files")
        download_futures = {}
        for item in rc.iterrows():
            filename = item[1]["filename"]
            filepath = item[1]["fullPath"]
            direction = item[1]["direction"]

            tiffFileName, ext = os.path.splitext(filename)
            tiffFileName += ".tif"

            if (
                not Path(outdir, filename).exists()
                and not Path(outdir, tiffFileName).exists()
            ):
                remoteFile = filepath
                localFile = str(Path(outdir, filename))
                download_futures[executor.submit(fetch_file, remoteFile, localFile)] = (
                    localFile,
                    remoteFile,
                    direction,
                )

        for future in as_completed(download_futures):
            filename, filepath, direction = download_futures[future]
            logging.info(f"Finished downloading: {str(Path(filename).name)}")

        logging.info(f"Finished downloading {len(rc)} files")
    rc = prep_with_snap(rc, bounds, outdir, nworkers=nworkers)
    return rc


def metadata(
    rc: gpd.GeoDataFrame, bounds: List[List[float]], outdir: str
) -> gpd.GeoDataFrame:
    """_summary_

    Args:
        rc (gpd.GeoDataFrame): _description_
        bounds (List[List[float]]): _description_
        outdir (str): _description_

    Returns:
        gpd.GeoDataFrame: _description_
    """
    outfiles = []
    for item in rc.iterrows():
        filename = item[1]["filename"]
        processed_file = filename.replace(".zip", ".tif")
        if Path(outdir, processed_file).exists():
            outfiles.append(str(Path(outdir, processed_file)))
    rc["processed_files"] = outfiles
    return rc


@click.command()
@click.option("--config", help="Config file for running processing")
@click.option(
    "--option",
    help="processing option",
    type=click.Choice(["fetch", "metadata"]),
    default="fetch",
)
def job(config: str, option: str):
    """_summary_

    Args:
        config (str): _description_
        option (str): _description_
    """
    with open(config, "r") as inp:
        jobConfig = yaml.safe_load(inp)

    os.chdir(jobConfig.get("WORKDIR"))
    # read_s1_metadata("/home/gar305/Documents/geostack/sentinelData/sentinelCodeBase/sentinel_toolkit/sentinel_toolkit/parser/S1A_IW_GRDH_1SDV_20141004T230448_20141004T230503_002686_002FFD_2198.xml")
    # read_s1_metadata("https://thredds.nci.org.au/thredds/fileServer/fj7/Copernicus/Sentinel-1/C-SAR/GRD/2014/2014-10/00N095E-05S100E/S1A_IW_GRDH_1SDV_20141004T230448_20141004T230503_002686_002FFD_2198.xml")

    bounds = jobConfig.get("BOUNDS")

    count = 0
    for year in jobConfig.get("YEARS"):
        job_summary_file = Path(Path.cwd(), f"job_summary_{year}.csv")
        if job_summary_file.exists():
            job_summary = pd.read_csv(job_summary_file)

        for month in jobConfig.get("MONTHS"):
            outdir = Path(Path.cwd(), f"{year}")
            outdir.mkdir(parents=True, exist_ok=True)
            logging.info(f"Processing month: {month} for year: {year}")
            if month < 7:
                rc = get_data_collection(
                    jobConfig.get("COLLECTION"),
                    year,
                    month,
                    bbox=bounds,
                    search_method=jobConfig.get("SEARCH_METHOD"),
                )
                if rc is not None:
                    rc: gpd.GeoDataFrame = rc[
                        rc["overlap"] >= jobConfig.get("OVERLAP")
                    ].reset_index(drop=True)

                    if option == "fetch":
                        start = default_timer()
                        logging.info(f"Processing started at: {datetime.now()}")
                        _ = fetcher(rc, bounds, outdir)
                        end = default_timer()
                        logging.info(
                            f"Time taken in processing = {end - start} seconds"
                        )
                    elif option == "metadata":
                        rc = metadata(rc, bounds, outdir)

                    if count == 0:
                        out_df = rc.copy(deep=True)
                    else:
                        out_df = pd.concat((out_df, rc))

                    count += 1
            else:
                if option == "fetch":
                    rc = get_SARA_collection(
                        jobConfig.get("COLLECTION"),
                        year,
                        month,
                        bbox=bounds,
                        fetch=True,
                        outdir=outdir,
                    )
                    rc = prep_with_snap(rc, bounds, outdir)
                elif option == "metadata":
                    rc = get_SARA_collection(
                        jobConfig.get("COLLECTION"), year, month, bbox=bounds
                    )

                if count == 0:
                    out_df = rc.copy(deep=True)
                else:
                    out_df = pd.concat((out_df, rc))

                count += 1

        if job_summary_file.exists():
            merged_df: pd.DataFrame = pd.concat((job_summary, out_df))
            merged_df = merged_df.sort_values(by="date")
            merged_df = merged_df.reset_index(drop=True)
            merged_df.to_csv(job_summary_file)
        else:
            out_df = out_df.sort_values(by="date")
            out_df = out_df.reset_index(drop=True)
            out_df.to_csv(job_summary_file)


if __name__ == "__main__":
    job()

    # os.chdir(
    #     "/home/gar305/Documents/geostack/sentinelData/sentinelCodeBase/sentinel_toolkit/debug"
    # )
    # # read_s1_metadata("/home/gar305/Documents/geostack/sentinelData/sentinelCodeBase/sentinel_toolkit/sentinel_toolkit/parser/S1A_IW_GRDH_1SDV_20141004T230448_20141004T230503_002686_002FFD_2198.xml")
    # # read_s1_metadata("https://thredds.nci.org.au/thredds/fileServer/fj7/Copernicus/Sentinel-1/C-SAR/GRD/2014/2014-10/00N095E-05S100E/S1A_IW_GRDH_1SDV_20141004T230448_20141004T230503_002686_002FFD_2198.xml")

    # bounds = [[114.431628, -8.061622], [115.712436, -8.849259]]

    # for year in [2023, 2024]:
    #     for month in [2, 3]:
    #         rc = get_data_collection(
    #             "s1", year, month, bounds,
    #             search_method="intersect"
    #         )
    #         rc = rc[rc["overlap"] >= 25.0].reset_index(drop=True)

    #         start = default_timer()
    #         logging.info(f"Processing started at: {datetime.now()}")
    #         main(rc)
    #         end = default_timer()
    #         logging.info(f"Time taken in processing = {end - start} seconds")