import logging
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import List

import click
import earthaccess
import yaml
from fsspec.implementations.http import HTTPFileSystem
from shapely.geometry import box

# sys.path.append("../../sentinel_toolkit")
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from app.services.sentinel_toolkit_lib.common import fetch_file
from app.services.sentinel_toolkit_lib.hls_fetcher import get_data_collection

logging.basicConfig(level=logging.INFO)


@click.command()
@click.option("--config", help="Config file for running processing", required=True)
def job(config: str):
    """_summary_

    Args:
        config (str): _description_
        option (str): _description_
    """
    with open(config, "r") as inp:
        jobConfig = yaml.safe_load(inp)

    os.chdir(jobConfig.get("WORKDIR"))
    bounds = jobConfig.get("BOUNDS")

    (xmin, ymin), (xmax, ymax) = bounds
    inputBounds = box(xmin, ymin, xmax, ymax)

    startDate = datetime.strptime(jobConfig["TIME_BOUNDS"][0], "%Y-%m-%d %H:%M:%S")
    endDate = datetime.strptime(jobConfig["TIME_BOUNDS"][1], "%Y-%m-%d %H:%M:%S")
    logging.info(f"startDate: {startDate} endDate: {endDate}")

    outdir = jobConfig.get("OUTDIR", os.getcwd())
    filter = jobConfig.get("filter")

    earthaccess.login()

    if filter is not None:
        rc, response = get_data_collection(
            jobConfig.get("COLLECTION"), startDate, endDate, inputBounds, filter=filter
        )
    else:
        rc, response = get_data_collection(
            jobConfig.get("COLLECTION"), startDate, endDate, inputBounds
        )

    logging.info(f"Downloading {len(rc)} files")
    try:
        earthaccess.download(response, outdir)
    except Exception as e:
        logging.error("Error downloading data", exc_info=e)


if __name__ == "__main__":
    job()