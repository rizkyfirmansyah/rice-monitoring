import logging
import os
import sys
from pathlib import Path

import click

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from app.services.hls_download import download_hls

logging.basicConfig(level=logging.INFO)


@click.command()
@click.option("--collection", default="HLSS30", show_default=True, help="HLSS30 | HLSL30 | ECO_L2T_STARS")
@click.option("--start", required=True, help="Start date YYYY-MM-DD")
@click.option("--end", required=True, help="End date YYYY-MM-DD")
@click.option("--minx", type=float, required=True, help="Bounding box minx (lon)")
@click.option("--miny", type=float, required=True, help="Bounding box miny (lat)")
@click.option("--maxx", type=float, required=True, help="Bounding box maxx (lon)")
@click.option("--maxy", type=float, required=True, help="Bounding box maxy (lat)")
@click.option("--outdir", default="data/sentinel_downloads/hlss30", show_default=True, help="Download output dir")
@click.option(
    "--version",
    default="2.0",
    show_default=True,
    help="HLS collection version passed via HLS_COLLECTION_VERSION env (earthaccess version filter).",
)
def job(collection: str, start: str, end: str, minx: float, miny: float, maxx: float, maxy: float, outdir: str, version: str):
    """
    Manual smoke test for HLS downloads using app.services.hls_download.download_hls.
    """
    os.environ["HLS_COLLECTION_VERSION"] = str(version)
    bounds = [[float(minx), float(miny)], [float(maxx), float(maxy)]
]
    result = download_hls(
        bounds=bounds,
        time_bounds=[start, end],
        collection=str(collection).upper(),
        outdir=str(outdir),
        logger=logging.getLogger("test_hls"),
        existing_filenames=None,
    )

    logging.info(
        "HLS smoke result: collection=%s range=%s granules_found=%s files_downloaded=%s outdir=%s",
        result.collection,
        result.time_bounds,
        result.granules_found,
        result.files_downloaded,
        result.outdir,
    )
    for p in (result.downloaded_files or [])[:10]:
        logging.info("  downloaded: %s", p)


if __name__ == "__main__":
    job()