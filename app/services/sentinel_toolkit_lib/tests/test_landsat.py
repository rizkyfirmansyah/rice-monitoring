import multiprocessing as mp
import os
import os.path as pth
import sys
import warnings
from collections import OrderedDict
from datetime import datetime
from fnmatch import fnmatch
from time import time

import requests
import yaml
from fsspec.implementations.http import HTTPFileSystem
from pyproj import Proj, transform
from shapely.geometry import Polygon, box
from pathlib import Path

# sys.path.append("../../sentinel_toolkit")
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

warnings.filterwarnings("ignore", category=FutureWarning)

os.environ["CPL_ZIP_ENCODING"] = "UTF-8"

global ON_NCI, has_geostack, Band_Name_Maps, Band_Resolution, GPT_EXE
has_geostack = False

GPT_EXE = "/usr/sbin/gpt"

if "gadi" in os.uname().nodename or "raijin" in os.uname().nodename:
    ON_NCI = True
else:
    ON_NCI = False

if not ON_NCI:
    sys.path.append("/home/gar305/Documents/geostack/py_build/python/src")
else:
    sys.path.append("/home/599/ng8210/geostack/py_build/python/src")


def get_landsat_prefix(collection):
    if collection == "ls5":
        prefix = "ga_ls5t"
    elif collection == "ls7":
        prefix = "ga_ls7e"
    elif collection == "ls8":
        prefix = "ga_ls8c"
    return prefix


def get_ard_dataset(item, collection):
    out_file_list = []
    for i, catalog in enumerate(item.child_catalogs, 0):
        for dset in catalog.datasets:
            if fnmatch(
                pth.basename(dset),
                f"{get_landsat_prefix(collection)}_nbart_*_band??.tif",
            ):
                out_file_list.append(dset)
            elif fnmatch(
                pth.basename(dset), f"{get_landsat_prefix(collection)}_oa_*_fmask.tif"
            ):
                out_file_list.append(dset)
            elif fnmatch(
                pth.basename(dset),
                f"{get_landsat_prefix(collection)}_ard_*.odc-metadata.yaml",
            ):
                out_file_list.append(dset)
    return out_file_list


def parse_ard_catalog(item, collection, year, month):
    filelist = []
    if ON_NCI:
        prefix = "/g/data"
    else:
        prefix = "http://dapds00.nci.org.au/thredds/catalog"

    if collection == "ls5":
        url = f"{prefix}/xu18/{get_landsat_prefix(collection)}_ard_3"
    elif collection == "ls7":
        url = f"{prefix}/xu18/{get_landsat_prefix(collection)}_ard_3"
    elif collection == "ls8":
        url = f"{prefix}/xu18/{get_landsat_prefix(collection)}_ard_3"

    yyyy = None
    if fnmatch(item.url, f"{url}/???/???/????/catalog.xml"):
        yyyy = int(item.url.replace(f"{url}", "").split("/")[3])
        mm = None
    elif fnmatch(item.url, f"{url}/???/???/????/??/*"):
        yyyy = int(item.url.replace(f"{url}", "").split("/")[3])
        mm = int(item.url.replace(f"{url}", "").split("/")[4])

    if isinstance(item, tds_client.Catalog):
        for _item in item.child_catalogs:
            filelist += parse_ard_catalog(_item, collection, year, month)
            if yyyy is not None and mm is not None:
                if yyyy == year and mm == month:
                    filelist += get_ard_dataset(item, collection)
    return filelist


def parse_product_region(item, collection, year, month):
    inpList = parse_ard_catalog(item, collection, year, month)

    region_code = []
    for item in inpList:
        code = pth.basename(item).split("_")[4]
        if code not in region_code:
            region_code.append(code)
    tstamps = []
    for item in inpList:
        tstamp = pth.basename(item).split("_")[5]
        if tstamp not in tstamps:
            tstamps.append(tstamp)

    split_files = OrderedDict()
    for code in region_code:
        if code not in split_files:
            split_files[code] = OrderedDict()
        for dt in tstamps:
            if dt not in split_files[code]:
                split_files[code][dt] = []

            for item in inpList:
                if (
                    code == pth.basename(item).split("_")[4]
                    and dt == pth.basename(item).split("_")[5]
                ):
                    split_files[code][dt].append(item)
    return split_files


def get_ard_files(fileName):
    if not pth.exists(pth.join(os.getcwd(), "ls5")):
        os.mkdir(pth.join(os.getcwd(), "ls5"))

    url = f"http://dapds00.nci.org.au/thredds/fileServer/{fileName}"
    with requests.get(url) as source:
        assert source.status_code == 200
        with open(
            pth.join(os.getcwd(), "ls5", pth.basename(fileName)), "wb"
        ) as outfile:
            outfile.write(source.content)


def check_ard_intersection(bbox, tileBox):
    bounding_box = box(*bbox)
    return bounding_box.intersects(tileBox)


def get_tile_polygon(file_url):
    if ON_NCI:
        url = f"/g/data/{file_url}"
        with open(url, "r") as finp:
            inp = finp.read()
    else:
        url = f"http://dapds00.nci.org.au/thredds/fileServer/{file_url}"
        fs = HTTPFileSystem()
        filehandle = fs.open(url)
        inp = filehandle.read().decode()

    finp = yaml.load(inp, Loader=yaml.FullLoader)

    coordinates = finp["geometry"]["coordinates"]
    crs = finp["crs"]
    out_coord = []
    for coord in coordinates[0]:
        (
            y_p,
            x_p,
        ) = transform(finp["crs"], Proj("epsg:4326"), *coord)
        out_coord.append([x_p, y_p])

    if not ON_NCI:
        fs.clear_instance_cache()
        del fs
    out_poly = Polygon(out_coord)
    return out_poly


def prune_ard_files(item, collection, year, month, bbox):
    fileCollection = parse_product_region(item, collection, year, month)

    out_files = OrderedDict()
    for code in fileCollection:
        if code not in out_files:
            out_files[code] = OrderedDict()
        for dt in fileCollection[code]:
            if dt not in out_files[code]:
                out_files[code][dt] = []
            for item in fileCollection[code][dt]:
                if pth.basename(item).endswith("odc-metadata.yaml"):
                    tile_polygon = get_tile_polygon(item)
                    if check_ard_intersection(bbox, tile_polygon):
                        out_files[code] = fileCollection[code]
    return out_files


if __name__ == "__main__":
    collection = "ls8"
    yyyy = 2017
    mm = 5
    xmin = 149
    ymax = -30
    xmax = 152
    ymin = -33

    bbox = [xmin, ymin, xmax, ymax]

    if ON_NCI:
        prefix = "/g/data"
    else:
        prefix = "http://dapds00.nci.org.au/thredds/catalog"

    if collection == "ls5":
        if yyyy > 2010 or yyyy < 1989:
            raise ValueError("landsat5 is only available between 1989 and 2010")
        if ON_NCI:
            client = f"{prefix}/xu18/{get_landsat_prefix(collection)}_ard_3"
        else:
            client = tds_client.Client(
                url=f"{prefix}/xu18/{get_landsat_prefix(collection)}_ard_3"
            )
    elif collection == "ls7":
        if yyyy > 2018 or yyyy < 1999:
            raise ValueError("landsat7 is only available between 1999 and 2018")
        if ON_NCI:
            client = f"{prefix}/xu18/{get_landsat_prefix(collection)}_ard_3"
        else:
            client = tds_client.Client(
                url=f"{prefix}/xu18/{get_landsat_prefix(collection)}_ard_3"
            )
    elif collection == "ls8":
        if yyyy < 2013:
            raise ValueError("landsat8 is only available after 2013")
        if ON_NCI:
            client = f"{prefix}/xu18/{get_landsat_prefix(collection)}_ard_3"
        else:
            client = tds_client.Client(
                url=f"{prefix}/xu18/{get_landsat_prefix(collection)}_ard_3"
            )

    catalog = tds_client.Catalog(client.catalog_url, client)
    print(f"Start time of processing = {datetime.now()}")
    start = time()
    dataCollection = OrderedDict()

    inp_args = [(item, collection, yyyy, mm, bbox) for item in catalog.child_catalogs]

    with mp.Pool(processes=10) as pool:
        dataFiles = pool.starmap(prune_ard_files, inp_args)

    dataCollection = OrderedDict()
    for item in dataFiles:
        for code in item:
            for dt in item[code]:
                if len(item[code][dt]) > 0:
                    if code not in dataCollection:
                        dataCollection[code] = OrderedDict()
                    dataCollection[code][dt] = item[code][dt]
    end = time()
    print(f"Time taken to process = {(end - start)/3600}h")

    for item in dataCollection:
        for dt in dataCollection[item]:
            print(item, dt, len(dataCollection[item][dt]))