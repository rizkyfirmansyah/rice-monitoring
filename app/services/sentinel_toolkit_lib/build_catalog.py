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
from typing import Any, List, Tuple

import fsspec
import geopandas as gpd
import numpy as np
import psutil
import shapely
from drb.drivers.http import HTTPOAuth2
from pygssearch import OdataSource, query_builder, query_controls_builder
from pygssearch.source.download import Download
from pyproj import CRS
from shapely import from_wkt
from shapely.geometry import Polygon, box
from siphon.catalog import CatalogRef, TDSCatalog
from xsdata.formats.dataclass.parsers import XmlParser

from app.services import config_store

logger = logging.getLogger(__name__)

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

warnings.filterwarnings("ignore", category=FutureWarning)

os.environ["CPL_ZIP_ENCODING"] = "UTF-8"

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
        if not Path(str(filepath)).exists():
            raise RuntimeError(f"S1 metadata file not found locally: {filepath}")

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
    mm: int = 1,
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

    user, password = None, None
    try:
        rcFile = netrc()
        entry = rcFile.hosts.get("catalogue.copernicus.gov.au")
        if entry:
            user, password = entry[0], entry[2]
    except Exception:
        pass
    if not str(user or "").strip() or not str(password or "").strip():
        user = config_store.get_str("COPERNICUS_USERNAME", "")
        password = config_store.get_str("COPERNICUS_PASSWORD", "")
    if not str(user).strip() or not str(password).strip():
        raise RuntimeError(
            "catalogue.copernicus.gov.au credentials missing: add ~/.netrc entry or "
            "COPERNICUS_USERNAME/COPERNICUS_PASSWORD in .env"
        )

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
    query_controls = query_controls_builder(
        orders=("ContentLength",), skip=0, limit=100, expand="Attributes"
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

        orbitalDirection = ""
        for attr in item.get("Attributes") or []:
            if attr.get("Name") == "orbitDirection":
                orbitalDirection = str(attr.get("Value") or "")
                break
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
    outdir = kwargs.get("outdir") or gettempdir()
    fileList = []
    query_controls = query_controls_builder(orders=("ContentLength",), skip=0, limit=30)
    products = source.request_products(query, query_controls)
    for product in products:
        zipFileName = product.get("Name")
        fileList.append(os.path.join(outdir, zipFileName))

    availableCount = 0
    if kwargs.get("fetch"):
        count = 0
        while availableCount < len(fileList) and count < 5:
            if count > 0:
                logger.info(f"Attempting another download, try {count+1}")

            # fetch files
            # Prepare download manager
            dm = Download(
                output_folder=outdir, verify=True, quiet=True, threads=2
            )

            query_controls = query_controls_builder(
                orders=("ContentLength",), skip=0, limit=30
            )
            products = source.request_products(query, query_controls)
            for product in products:
                zipFileName = product.get("Name")
                tiffFileName = zipFileName.replace(".zip", ".tif")

                if not os.path.exists(
                    os.path.join(outdir, zipFileName)
                ) and not os.path.exists(
                    os.path.join(outdir, tiffFileName)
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
    prefix = str(config["DATA_SOURCE"]["remote"]).rstrip("/")
    if not get_server_status(prefix):
        # Env SSH_SERVER_CONN overrides config; default False = skip SSH fallback when Thredds unreachable
        default_ssh_conn = config.get("DATA_SOURCE", {}).get("ssh_server_conn", False)
        if not config_store.get_bool("SSH_SERVER_CONN", default_ssh_conn):
            logger.info(
                "Remote Thredds server is unreachable and SSH fallback is disabled (SSH_SERVER_CONN=False). "
                "Skipping this source. Set SSH_SERVER_CONN=True to allow SSH connection to NCI."
            )
            return None
        prefix = config["DATA_SOURCE"]["local"]
        ssh_server = config["DATA_SOURCE"]["ssh_server"]
        ssh_client = get_ssh_client(ssh_server, **kwargs)
        sftp_client = ssh_client.open_sftp()
        atexit.register(sftp_client.close)

    if bbox is None:
        logger.debug("bounding box cannot be None")
        raise ValueError("bounding box cannot be None")

    if collection == "s2":
        client = f"{prefix}/fj7/Copernicus/Sentinel-2/MSI/L2A/{yyyy}/{yyyy}-{mm:02d}"
    elif collection == "s1":
        client = f"{prefix}/fj7/Copernicus/Sentinel-1/C-SAR/GRD/{yyyy}/{yyyy}-{mm:02d}"
    elif collection in ("ls5", "ls7", "ls8"):
        client = f"{prefix}/xu18/{get_landsat_prefix(collection)}"
    else:
        raise ValueError(f"Unsupported collection: {collection}")

    if not is_remote_uri(client):
        raise RuntimeError(f"Remote-only mode requires a remote Thredds URL. Got: {client}")

    (xmin, ymin), (xmax, ymax) = bbox
    inputBounds = box(xmin, ymin, xmax, ymax)

    # Read month catalog
    catalog = TDSCatalog(f"{client}/catalog.xml")
    tile_distance: List[float] = []
    intersection: List[int] = []
    tileBounds: List[Any] = []
    for i, item in enumerate(catalog.catalog_refs, 0):
        if not isinstance(catalog.catalog_refs[i], CatalogRef):
            continue
        bounds = get_bounds(item, collection)
        dataBounds = box(bounds[0], bounds[2], bounds[1], bounds[3])
        tileBounds.append(dataBounds)
        if intersects(inputBounds, dataBounds):
            intersection.append(i)
        eucl_dist = get_distance(bounds, [xmin, xmax, ymin, ymax])
        tile_distance.append(eucl_dist)

    if collection in ["s2", "s1"]:
        if search_method == "dist":
            tile_idx = [int(np.argmin(tile_distance))] if tile_distance else []
            tile_bounds = [tileBounds[tile_idx[0]]] if tile_idx else []
        elif search_method == "intersect":
            tile_idx = list(intersection)
            tile_bounds = list(map(lambda s: tileBounds[s], tile_idx))
        else:
            raise ValueError(f"Unsupported search_method: {search_method}")

        datasets: dict = {}
        filePaths: dict = {}
        for i, idx in enumerate(tile_idx):
            sub_catalog = catalog.catalog_refs[idx].follow()
            datasets[tile_bounds[i]] = prune_data_sets(sub_catalog.datasets)
            fileUrls: List[str] = []
            for j, item in enumerate(sub_catalog.datasets):
                if item in datasets[tile_bounds[i]]:
                    urls = sub_catalog.datasets[j].access_urls
                    remoteFileUrl = urls.get("HTTPServer", urls.get("HTTPServer".lower()))
                    if remoteFileUrl is not None:
                        fileUrls.append(remoteFileUrl)
            filePaths[tile_bounds[i]] = fileUrls

        if len(datasets) == 0:
            return

        timestamps = {item: get_date_time(datasets[item], collection=collection) for item in datasets}

        timestamp_list: List[Any] = []
        for item in timestamps:
            timestamp_list += timestamps[item]

        dataset_list: List[str] = []
        for item in datasets:
            dataset_list += datasets[item]

        geom_list: List[Any] = []
        for item in datasets:
            geom_list += [item] * len(datasets[item])

        filePath_list: List[str] = []
        for item in filePaths:
            filePath_list += filePaths[item]

        df = {"date": timestamp_list, "filename": dataset_list, "fullPath": filePath_list, "geometry": geom_list}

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
            pruned_index, overlap_area = prune_s1files_with_footprint(tileOutlines, inputBounds)
            df["geometry"] = tileOutlines
            df["direction"] = tileDirection
            df["metadata"] = metadataFiles

        gdf = gpd.GeoDataFrame.from_dict(df, crs=CRS.from_epsg(4326), geometry="geometry")
        if collection == "s1":
            gdf = gdf.iloc[pruned_index]
            gdf["overlap"] = overlap_area
        gdf = gdf.sort_values(by="date").reset_index(drop=True)
        return gdf

    raise ValueError(f"Unsupported collection: {collection}")
