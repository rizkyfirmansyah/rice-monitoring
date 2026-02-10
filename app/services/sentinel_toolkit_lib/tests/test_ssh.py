import os.path as pth
import stat
import sys

import click
import geopandas as gpd
import numpy as np
from pyproj import CRS
from shapely.geometry import box
from pathlib import Path

# make some modification over the original code: https://github.com/csiro/sentinel_toolkit/blob/main/tests/test_ssh.py#L11
# sys.path.append("../../sentinel_toolkit")
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from app.services.sentinel_toolkit_lib.build_catalog import (
    get_date_time,
    get_s1_footprint,
    get_s1_metadata,
    intersects,
    prune_data_sets,
    prune_s1files_with_footprint,
    read_s1_metadata,
)
from app.services.sentinel_toolkit_lib.common import (
    check_intersection,
    get_bounds,
    get_distance,
    get_ssh_client,
)
from app.services.sentinel_toolkit_lib.config.config import config


@click.command()
@click.option("--key_filename", help="path to key file for ssh access")
@click.option("--username", help="username for ssh access")
@click.option("--yyyy", type=int, help="year")
@click.option("--mm", type=int, help="month")
def main(key_filename: str, username: str, yyyy: int, mm: int):
    collection = "s1"
    (xmin, ymin), (xmax, ymax) = [[114.431628, -8.061622], [115.712436, -8.849259]]
    inputBounds = box(xmin, ymin, xmax, ymax)

    dataset = []
    tile_distance = []
    count = 0
    intersection = []
    tileBounds = []
    search_method = "intersect"

    prefix = config["DATA_SOURCE"]["local"]
    if not prefix:
        raise ValueError("The 'local' key in 'DATA_SOURCE' is missing or None in the config file.")
    client = f"{prefix}/fj7/Copernicus/Sentinel-1/C-SAR/GRD/{yyyy}/{yyyy}-{mm:02d}"

    ssh_server = config["DATA_SOURCE"]["ssh_server"]
    if not ssh_server:
        raise ValueError("The 'ssh_server' key in 'DATA_SOURCE' is missing or None in the config file.")
    ssh_client = get_ssh_client(
        ssh_server, username=username, key_filename=key_filename
    )
    sftp_client = ssh_client.open_sftp()
    sftp_client.chdir(client)

    list_of_dir = sftp_client.listdir()
    lstat = sftp_client.lstat(list_of_dir[0])

    sftp_client.chdir(list_of_dir[0])
    list_of_files = sftp_client.listdir()
    lstat = sftp_client.lstat(list_of_files[0])

    sftp_client.chdir(client)
    catalog = sftp_client.listdir()
    for i, item in enumerate(catalog, 0):
        if stat.S_ISDIR(sftp_client.lstat(pth.join(client, item)).st_mode):
            bounds = get_bounds(item, collection)
            dataBounds = box(bounds[0], bounds[2], bounds[1], bounds[3])
            tileBounds.append(dataBounds)
            if intersects(inputBounds, dataBounds):
                intersection.append(i)

            if collection in ["s1", "s2"]:
                eucl_dist = get_distance(bounds, [xmin, xmax, ymin, ymax])
                tile_distance.append(eucl_dist)

    if search_method == "dist":
        tile_idx = [np.argmin(tile_distance)]
        tile_bounds = [tileBounds[tile_idx]]
    elif search_method == "intersect":
        tile_idx = intersection
        tile_bounds = list(map(lambda s: tileBounds[s], tile_idx))

    datasets = {}
    filePaths = {}

    for i, idx in enumerate(tile_idx):
        sub_catalog = pth.join(client, catalog[idx])
        datasets[tile_bounds[i]] = prune_data_sets(sftp_client.listdir(sub_catalog))
        fileUrls = []
        for j, item in enumerate(sftp_client.listdir(sub_catalog)):
            if item in datasets[tile_bounds[i]]:
                fileUrls.append(pth.join(client, catalog[idx], item))
        filePaths[tile_bounds[i]] = fileUrls

    if len(datasets) > 0:
        timestamps = {}
        for item in datasets:
            timestamps[item] = get_date_time(datasets[item], collection=collection)
    else:
        raise ValueError("dataset is empty, no dataset found")

    # build data frame
    timestamp_list = []
    for item in timestamps:
        timestamp_list += timestamps[item]

    dataset_list = []
    for item in datasets:
        dataset_list += datasets[item]

    geom_list = []
    for item in datasets:
        geom_list += [item] * len(datasets[item])

    filePath_list = []
    for item in filePaths:
        filePath_list += filePaths[item]

    df = {
        "date": timestamp_list,
        "filename": dataset_list,
        "fullPath": filePath_list,
        "geometry": geom_list,
    }

    metadataFiles, _ = get_s1_metadata(filePath_list)
    tileOutlines = list(
        map(
            lambda meta: get_s1_footprint(meta),
            map(
                lambda s: read_s1_metadata(
                    s, username=username, key_filename=key_filename
                ),
                metadataFiles,
            ),
        )
    )
    tileDirection = list(
        map(
            lambda s: read_s1_metadata(
                s, username=username, key_filename=key_filename
            ).pass_value.direction.strip(),
            metadataFiles,
        )
    )
    pruned_index, overlap_area = prune_s1files_with_footprint(tileOutlines, inputBounds)

    df["geometry"] = tileOutlines
    df["direction"] = tileDirection
    df["metadata"] = metadataFiles

    gdf = gpd.GeoDataFrame.from_dict(df, crs=CRS.from_epsg(4326), geometry="geometry")
    if collection == "s1":
        gdf = gdf.iloc[pruned_index]
        gdf["overlap"] = overlap_area
    gdf = gdf.sort_values(by="date").reset_index(drop=True)
    sftp_client.close()
    ssh_client.close()


if __name__ == "__main__":
    main()