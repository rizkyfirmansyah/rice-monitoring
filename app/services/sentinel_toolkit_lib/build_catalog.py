import atexit
import json
import logging
import os
import os.path as pth
import re
import stat
import sys
import tempfile
import uuid
import warnings
from calendar import monthrange
from functools import partial
from glob import glob
from netrc import netrc
from pathlib import Path
from tempfile import gettempdir
from typing import List, Tuple

import fsspec
import geopandas as gpd
import numpy as np
import psutil
import shapely
from drb.drivers.http import HTTPOAuth2
from loguru import logger
from pygssearch import OdataSource, query_builder, query_controls_builder
from pygssearch.source.download import Download
from pyproj import CRS
from shapely import from_wkt
from shapely.geometry import Polygon, box
from siphon.catalog import CatalogRef, TDSCatalog
from xsdata.formats.dataclass.parsers import XmlParser

from .common import (
    check_intersection,
    delete_file,
    get_bounds,
    get_date_time,
    get_distance,
    get_landsat_datasets,
    get_landsat_prefix,
    get_server_status,
    get_ssh_client,
    prune_data_sets,
    prune_landsat,
)
from .config.config import config
from .parser.generated import AuscophubSafeFiledescription
from app.services import config_store

logger.add(
    "fetcher_{time:YYYY-MM-DD}.log",
    format="{time:YYYY-MM-DD} - {level} - {message}",
    mode="a",
)

warnings.filterwarnings("ignore", category=FutureWarning)

os.environ["CPL_ZIP_ENCODING"] = "UTF-8"

global ON_NCI, GPT_EXE

GPT_EXE = config["GPT_EXE"]
assert Path(GPT_EXE).is_file(), "GPT installation is not valid"

if "gadi" in os.uname().nodename or "raijin" in os.uname().nodename:
    ON_NCI = True
else:
    ON_NCI = False

MEMORY_INFO = psutil.disk_usage("/")
AVAILABLE_MEMORY = MEMORY_INFO.free


def is_remote_uri(path: str) -> bool:
    """Finds URLs of the form protocol:// or protocol::
    This also matches for http[s]://, which were the only remote URLs
    supported in <=v0.16.2.

    It now also supports /vsicurl/protocol://
    """
    rc = bool(re.search(r"^[a-z\/]*[a-z][a-z0-9]*(\://|\:\:)", path))
    return rc


def get_s1_footprint(metadata) -> Polygon:
    esa_tileoutline_footprint = from_wkt(metadata.esa_tileoutline_footprint_wkt.strip())
    return esa_tileoutline_footprint


def read_s1_metadata(filepath: str, **kwargs):
    parser = XmlParser()
    if is_remote_uri(filepath):
        fs = fsspec.filesystem("http")
    else:
        fs = fsspec.filesystem("file")
        # If file is local, read directly. SSH fallback is opt-in (NCI/HPC only).
        if not Path(str(filepath)).exists() and (not ON_NCI):
            ssh_enabled = config_store.get_bool("SENTINEL_TOOLKIT_SSH_ENABLED", False)
            if ssh_enabled:
                ssh_server = config["DATA_SOURCE"].get("ssh_server")
                if not ssh_server:
                    raise RuntimeError("SENTINEL_TOOLKIT_SSH_ENABLED=1 but DATA_SOURCE.ssh_server is not set")
                ssh_client = get_ssh_client(ssh_server, **kwargs)
                sftp_client = ssh_client.open_sftp()
                tmp_file = os.path.join(tempfile.gettempdir(), os.path.basename(filepath))
                sftp_client.get(filepath, tmp_file)
                sftp_client.close()
                atexit.register(partial(delete_file, tmp_file))
                filepath = tmp_file
            else:
                raise RuntimeError(
                    f"S1 metadata file not found locally: {filepath}. "
                    "SSH fallback is disabled. If you are on NCI/HPC, set SENTINEL_TOOLKIT_SSH_ENABLED=1."
                )

    with fs.open(filepath, "rb") as fin:
        metadata = parser.parse(fin, AuscophubSafeFiledescription)
    return metadata


def get_s1_metadata(filepaths: List[str]) -> Tuple[List[str]]:
    outfiles = []
    filenames = []
    for file in filepaths:
        outfiles.append(file.replace(".zip", ".xml"))
        filenames.append(pth.basename(file).replace(".zip", ".xml"))
    return outfiles, filenames


def intersects(outer, inner) -> bool:
    rc = any([inner.touches(outer), inner.intersects(outer), inner.within(outer)])
    return rc


def prune_s1files_with_footprint(footprints, bounds) -> Tuple[List[int], List[float]]:
    item_index = []
    item_fraction = []
    for i, item in enumerate(footprints):
        if intersects(bounds, item):
            intersection = shapely.intersection(bounds, item)
            area_fraction = (intersection.area / bounds.area) * 100.0
            item_index.append(i)
            item_fraction.append(area_fraction)
    return item_index, item_fraction


def get_SARA_collection(
    collection: str = "s1",
    yyyy: int = 2025,
    mm: int = 7,
    bbox: List[Tuple[float, float]] = None,
    search_method: str = "dist",
    **kwargs,
) -> gpd.GeoDataFrame:
    # authenticate with new Copernicus data service
    service = "https://catalogue.copernicus.gov.au/odata/v1"
    token_url = (
        "https://auth.copernicus.gov.au/realms/gss/protocol/openid-connect/token"
    )
    client_id = "copernicus-au-public"

    rcFile = netrc()
    user = rcFile.hosts.get("catalogue.copernicus.gov.au")[0]
    password = rcFile.hosts.get("catalogue.copernicus.gov.au")[2]

    auth = HTTPOAuth2(
        username=user, password=password, token_url=token_url, client_id=client_id
    )
    source = OdataSource(service=service, auth=auth)

    startDate = f"{yyyy}-{mm:02d}-01"
    endDay = monthrange(yyyy, mm)[1]
    endDate = f"{yyyy}-{mm:02d}-{endDay}"

    MISSION_MAP = {"s1": 1, "s2": 2}

    product_type = None
    instrument = None

    mission = MISSION_MAP.get(collection)
    if mission == 1:
        instrument = "SAR"
        product_type = "IW_GRDH_1S"
        logger.info(f"Downloading {instrument} {product_type}")

    geometry = gpd.GeoSeries(
        box(bbox[0][0], bbox[0][1], bbox[1][0], bbox[1][1])
    ).__geo_interface__
    temp_name = os.path.join(gettempdir(), str(uuid.uuid4()) + ".geojson")
    with open(temp_name, "w") as outfile:
        json.dump(geometry, outfile)

    query = query_builder(
        mission=mission,
        geometry=temp_name,
        date=(startDate, endDate),
        product_type=product_type,
        instrument=instrument,
    )
    query_controls = query_controls_builder(orders=("ContentLength",), skip=0, limit=30)

    query_controls = query_controls_builder(
        orders=("ContentLength",), skip=0, limit=30, expand="Attributes"
    )

    response = source.request(
        query=query,
        query_controls=query_controls,
        include=(
            "Name",
            "Id",
            "GeoFootprint",
            "Attributes",
            "OriginDate",
            "ContentLength",
        ),
    )

    memoryRequired = 0
    for item in response:
        memoryRequired += int(item.get("ContentLength"))

    if memoryRequired >= 0.8 * AVAILABLE_MEMORY:
        logger.debug(
            f"Available memory is not sufficient, "
            + f"require {memoryRequired/(1024**3)} Gb memory"
        )

    dateList = []
    fileList = []
    footPrintList = []
    tileDirection = []
    tileDistance = []

    for item in response:
        fileList.append(item["Name"])
        geom = Polygon(item["GeoFootprint"]["coordinates"][0])
        footPrintList.append(geom)
        dateList.append(item["OriginDate"])

        eucl_dist = get_distance(
            geom.bounds, box(bbox[0][0], bbox[0][1], bbox[1][0], bbox[1][1]).bounds
        )
        tileDistance.append(eucl_dist)

        for attr in item["Attributes"]:
            if attr["Name"] == "orbitDirection":
                orbitalDirection = attr["Value"]
                tileDirection.append(orbitalDirection)

    df = {
        "date": dateList,
        "filename": fileList,
        "fullPath": fileList,
        "geometry": footPrintList,
        "direction": tileDirection,
    }

    _, overlap_area = prune_s1files_with_footprint(
        footPrintList, box(bbox[0][0], bbox[0][1], bbox[1][0], bbox[1][1])
    )

    gdf = gpd.GeoDataFrame.from_dict(df, crs=CRS.from_epsg(4326), geometry="geometry")
    if collection == "s1":
        gdf["overlap"] = overlap_area
    gdf = gdf.sort_values(by="date").reset_index(drop=True)
    logger.info(f"Downloading {len(gdf)} files")

    # get list of files that needs to be fetched
    fileList = []
    query_controls = query_controls_builder(orders=("ContentLength",), skip=0, limit=30)
    products = source.request_products(query, query_controls)
    for product in products:
        zipFileName = product.get("Name")
        fileList.append(os.path.join(kwargs.get("outdir"), zipFileName))

    if kwargs.get("fetch"):
        availableCount = 0
        count = 0
        while availableCount < len(fileList) and count < 5:
            if count > 0:
                logger.info(f"Attempting another download, try {count+1}")

            # fetch files
            # Prepare download manager
            dm = Download(
                output_folder=kwargs.get("outdir"), verify=True, quiet=True, threads=2
            )

            query_controls = query_controls_builder(
                orders=("ContentLength",), skip=0, limit=30
            )
            products = source.request_products(query, query_controls)
            for product in products:
                zipFileName = product.get("Name")
                tiffFileName = zipFileName.replace(".zip", ".tif")

                if not os.path.exists(
                    os.path.join(kwargs.get("outdir"), zipFileName)
                ) and not os.path.exists(
                    os.path.join(kwargs.get("outdir"), tiffFileName)
                ):
                    drb_product = source.drb_request_products(f'Id eq {product["Id"]}')[
                        0
                    ]
                    dm.submit(drb_product)
            if availableCount < len(fileList):
                dm.wait()

            for item in fileList:
                if os.path.exists(item):
                    availableCount += 1

            if availableCount == len(fileList):
                break
            count += 1

    if availableCount == len(fileList):
        logger.info(f"Finished downloading {availableCount} files")

    if availableCount < len(fileList):
        logger.debug(
            "Couldn't download all required files,"
            + f"file count required {len(fileList)}"
        )

    os.remove(temp_name)
    return gdf


def get_data_collection(
    collection: str = "s2",
    yyyy: int = 2020,
    mm: int = 1,
    bbox: List[Tuple[float, float]] = None,
    search_method: str = "dist",
    **kwargs,
) -> gpd.GeoDataFrame:
    # Prefer remote Thredds catalog when not on NCI; fall back to local/SSH only if the
    # specific month dataset URL is unreachable.
    sftp_client = None
    ssh_enabled = config_store.get_bool("SENTINEL_TOOLKIT_SSH_ENABLED", False)

    if ON_NCI:
        prefix = config["DATA_SOURCE"]["local"]
    else:
        prefix = config["DATA_SOURCE"]["remote"]

    if bbox is None:
        logger.debug("bounding box cannot be None")
        raise ValueError("bounding box cannot be None")

    # Build client path (remote or local) first, then validate reachability if remote.
    if collection == "s2":
        client = f"{prefix}/fj7/Copernicus/Sentinel-2/MSI/L2A/{yyyy}/{yyyy}-{mm:02d}"
    elif collection == "s1":
        client = f"{prefix}/fj7/Copernicus/Sentinel-1/C-SAR/GRD/{yyyy}/{yyyy}-{mm:02d}"
    elif collection == "ls5":
        if yyyy > 2010 or yyyy < 1989:
            logger.debug("landsat5 is only available between 1989 and 2010")
            raise ValueError("landsat5 is only available between 1989 and 2010")
        client = f"{prefix}/xu18/{get_landsat_prefix(collection)}"
    elif collection == "ls7":
        if yyyy > 2018 or yyyy < 1999:
            logger.debug("landsat7 is only available between 1999 and 2018")
            raise ValueError("landsat7 is only available between 1999 and 2018")
        client = f"{prefix}/xu18/{get_landsat_prefix(collection)}"
    elif collection == "ls8":
        if yyyy < 2013:
            logger.debug("landsat8 is only available after 2013")
            raise ValueError("landsat8 is only available after 2013")
        client = f"{prefix}/xu18/{get_landsat_prefix(collection)}"

    remote_client = client if is_remote_uri(client) else None
    if (not ON_NCI) and remote_client:
        # NOTE: The Thredds root `/thredds/catalog/` may return 404 even though child catalogs work.
        # So we check the specific month URL (e.g. .../2025/2025-01) instead of just the prefix root.
        if not get_server_status(remote_client):
            # Remote not reachable → fall back to local path; SSH is opt-in.
            prefix = config["DATA_SOURCE"]["local"]
            if collection == "s2":
                client = f"{prefix}/fj7/Copernicus/Sentinel-2/MSI/L2A/{yyyy}/{yyyy}-{mm:02d}"
            elif collection == "s1":
                client = f"{prefix}/fj7/Copernicus/Sentinel-1/C-SAR/GRD/{yyyy}/{yyyy}-{mm:02d}"
            elif collection in ("ls5", "ls7", "ls8"):
                client = f"{prefix}/xu18/{get_landsat_prefix(collection)}"

            if ssh_enabled:
                ssh_server = config["DATA_SOURCE"].get("ssh_server")
                if ssh_server:
                    ssh_client = get_ssh_client(ssh_server, **kwargs)
                    sftp_client = ssh_client.open_sftp()
                    atexit.register(sftp_client.close)

    (xmin, ymin), (xmax, ymax) = bbox
    inputBounds = box(xmin, ymin, xmax, ymax)

    dataset = []
    tile_distance = []
    count = 0
    intersection = []
    tileBounds = []
    if ON_NCI:
        catalog = os.listdir(client)
        for i, item in enumerate(catalog, 0):
            if pth.isdir(pth.join(client, item)):
                bounds = get_bounds(item, collection)
                dataBounds = box(bounds[0], bounds[2], bounds[1], bounds[3])
                tileBounds.append(dataBounds)
                if intersects(inputBounds, dataBounds):
                    intersection.append(i)

                if collection in ["s1", "s2"]:
                    eucl_dist = get_distance(bounds, [xmin, xmax, ymin, ymax])
                    tile_distance.append(eucl_dist)
                elif collection in ["ls5", "ls7", "ls8"]:
                    flag = check_intersection(
                        (xmin, ymin, xmax, ymax), bounds[2], bounds[3]
                    )
                    if flag:
                        count += 1
                        dataset += prune_landsat(
                            glob(pth.join(client, item, "*.nc")),
                            [xmin, ymin, xmax, ymax],
                            yyyy,
                        )
    else:
        if is_remote_uri(client):
            try:
                catalog = TDSCatalog(f"{client}/catalog.xml")
                for i, item in enumerate(catalog.catalog_refs, 0):
                    if isinstance(catalog.catalog_refs[i], CatalogRef):
                        if collection in ["s2", "s1"]:
                            bounds = get_bounds(item, collection)
                            dataBounds = box(bounds[0], bounds[2], bounds[1], bounds[3])
                            tileBounds.append(dataBounds)
                            if intersects(inputBounds, dataBounds):
                                intersection.append(i)

                            eucl_dist = get_distance(bounds, [xmin, xmax, ymin, ymax])
                            tile_distance.append(eucl_dist)
                        elif collection in ["ls5", "ls7", "ls8"]:
                            bounds_first = item.name
                            sub_cat = map(lambda s: s.name, item.follow().catalog_refs)
                            for bounds_second in sub_cat:
                                flag = check_intersection(
                                    (xmin, ymin, xmax, ymax),
                                    int(bounds_first),
                                    int(bounds_second),
                                )
                                if flag:
                                    count += 1
                                    datalist = get_landsat_datasets(item.href, yyyy, mm)
                                    dataset += prune_landsat(
                                        datalist, [xmin, ymin, xmax, ymax]
                                    )
            except Exception as e:
                pass
        else:
            # Local filesystem (preferred if user mounted datasets) OR SSH (opt-in)
            if Path(str(client)).exists():
                catalog = os.listdir(client)
                for i, item in enumerate(catalog, 0):
                    if pth.isdir(pth.join(client, item)):
                        bounds = get_bounds(item, collection)
                        dataBounds = box(bounds[0], bounds[2], bounds[1], bounds[3])
                        tileBounds.append(dataBounds)
                        if intersects(inputBounds, dataBounds):
                            intersection.append(i)
                        if collection in ["s1", "s2"]:
                            eucl_dist = get_distance(bounds, [xmin, xmax, ymin, ymax])
                            tile_distance.append(eucl_dist)
                        elif collection in ["ls5", "ls7", "ls8"]:
                            flag = check_intersection((xmin, ymin, xmax, ymax), bounds[2], bounds[3])
                            if flag:
                                count += 1
                                dataset += prune_landsat(
                                    glob(pth.join(client, item, "*.nc")),
                                    [xmin, ymin, xmax, ymax],
                                    yyyy,
                                )
            elif sftp_client is not None:
                catalog = sftp_client.listdir(client)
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
                    elif collection in ["ls5", "ls7", "ls8"]:
                        flag = check_intersection(
                            (xmin, ymin, xmax, ymax), bounds[2], bounds[3]
                        )
                        if flag:
                            count += 1
                            dataset += prune_landsat(
                                glob(pth.join(client, item, "*.nc")),
                                [xmin, ymin, xmax, ymax],
                                yyyy,
                            )
            else:
                raise RuntimeError(
                    f"Remote data source not reachable and local dataset path not found: {client}. "
                    "SSH fallback is disabled. If you are on NCI/HPC, set SENTINEL_TOOLKIT_SSH_ENABLED=1."
                )

    if collection in ["s2", "s1"]:
        if search_method == "dist":
            tile_idx = [np.argmin(tile_distance)]
            tile_bounds = [tileBounds[tile_idx]]
        elif search_method == "intersect":
            tile_idx = intersection
            tile_bounds = list(map(lambda s: tileBounds[s], tile_idx))

        datasets = {}
        filePaths = {}
        if ON_NCI:
            for i, idx in enumerate(tile_idx):
                datasets[tile_bounds[i]] = prune_data_sets(
                    os.listdir(pth.join(client, catalog[idx]))
                )
                filePaths[tile_bounds[i]] = datasets[tile_bounds[i]]
        else:
            if is_remote_uri(client):
                try:
                    for i, idx in enumerate(tile_idx):
                        sub_catalog = catalog.catalog_refs[idx].follow()
                        datasets[tile_bounds[i]] = prune_data_sets(sub_catalog.datasets)
                        fileUrls = []
                        for j, item in enumerate(sub_catalog.datasets):
                            if item in datasets[tile_bounds[i]]:
                                urls = sub_catalog.datasets[j].access_urls
                                remoteFileUrl = urls.get(
                                    "HTTPServer", urls.get("HTTPServer".lower())
                                )
                                if remoteFileUrl is not None:
                                    fileUrls.append(remoteFileUrl)
                        filePaths[tile_bounds[i]] = fileUrls

                except Exception as e:
                    logger.debug("Error encountered")
                    logging.error("Error encountered", exc_info=e)
                    raise e
            else:
                # assuming ssh access is available
                for i, idx in enumerate(tile_idx):
                    sub_catalog = pth.join(client, catalog[idx])
                    datasets[tile_bounds[i]] = prune_data_sets(
                        sftp_client.listdir(sub_catalog)
                    )
                    fileUrls = []
                    for j, item in enumerate(sftp_client.listdir(sub_catalog)):
                        if item in datasets[tile_bounds[i]]:
                            fileUrls.append(pth.join(client, item))
                    filePaths[tile_bounds[i]] = fileUrls

    if len(datasets) > 0:
        timestamps = {}
        for item in datasets:
            timestamps[item] = get_date_time(datasets[item], collection=collection)
    else:
        return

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

    if collection == "s1":
        metadataFiles, _ = get_s1_metadata(filePath_list)
        tileOutlines = list(
            map(
                lambda meta: get_s1_footprint(meta),
                map(lambda s: read_s1_metadata(s, **kwargs), metadataFiles),
            )
        )
        tileDirection = list(
            map(
                lambda s: read_s1_metadata(s, **kwargs).pass_value.direction.strip(),
                metadataFiles,
            )
        )
        pruned_index, overlap_area = prune_s1files_with_footprint(
            tileOutlines, inputBounds
        )

        df["geometry"] = tileOutlines
        df["direction"] = tileDirection
        df["metadata"] = metadataFiles

    gdf = gpd.GeoDataFrame.from_dict(df, crs=CRS.from_epsg(4326), geometry="geometry")
    if collection == "s1":
        gdf = gdf.iloc[pruned_index]
        gdf["overlap"] = overlap_area
    gdf = gdf.sort_values(by="date").reset_index(drop=True)
    return gdf
