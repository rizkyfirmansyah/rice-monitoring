import multiprocessing as mp
import os
import os.path as pth
import shutil
import sys
import warnings
from collections import OrderedDict
from copy import deepcopy
from fnmatch import fnmatch
from pathlib import Path
from time import time
from zipfile import ZipFile

import numpy as np
import requests
import yaml
from fsspec.implementations.http import HTTPFileSystem
from osgeo import gdal, osr
from pyproj import Proj, transform
from shapely.geometry import Polygon, box
from siphon.catalog import TDSCatalog
import logging

from .build_catalog import get_data_collection
from .common import get_date_time, get_file_server, get_landsat_prefix
from .config.config import config

warnings.filterwarnings("ignore", category=FutureWarning)

os.environ["CPL_ZIP_ENCODING"] = "UTF-8"
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

global has_geostack, Band_Name_Maps, Band_Resolution, GPT_EXE
global BAND_INDICES
has_geostack = False

# Remote-only mode: legacy NCI/HPC branching is disabled.
ON_NCI = False

BAND_INDICES = ["VSPI", "NDVI", "NDSI", "NBR", "NDWI", "BUI", "MNDWI", "RFDI"]

GPT_EXE = config["GPT_EXE"]
assert Path(GPT_EXE).is_file(), "GPT installation is not valid"

try:
    import geostack
    has_geostack = True
except ImportError:
    logger.info("geostack is not installed")

if has_geostack:
    from geostack.core import ProjectionParameters
    from geostack.raster import DataFileHandler, Raster, RasterCombinationType
    from geostack.runner import getSolver, runScript
    from geostack.utils import get_epsg


Band_Name_Maps = {
    "s2": {
        "B01": "aerosol",
        "B02": "blue",
        "B03": "green",
        "B04": "red",
        "B08": "nir",
        "B8A": "redEdge",
        "B11": "swir1",
        "B12": "swir2",
    },
    "ls7": {
        "B01": "blue",
        "B02": "green",
        "B03": "red",
        "B04": "nir",
        "B05": "swir1",
        "B07": "swir2",
    },
    "ls8": {
        "B01": "aerosol",
        "B02": "blue",
        "B03": "green",
        "B04": "red",
        "B05": "nir",
        "B06": "swir1",
        "B07": "swir2",
    },
}


Band_Resolution = {
    "s2": {
        "B01": "R60m",
        "B02": "R10m",
        "B03": "R10m",
        "B04": "R10m",
        "B08": "R10m",
        "B8A": "R20m",
        "B11": "R20m",
        "B12": "R20m",
    }
}


def get_band_ID_from_name(band_name, collection):
    if collection not in ["s2", "ls7", "ls8"]:
        return KeyError(f"{collection} is not implemented")
    band_names = [Band_Name_Maps[collection][key] for key in Band_Name_Maps[collection]]
    if band_name not in band_names:
        raise KeyError(
            f"{band_name} is not a valid band name for {collection} collection"
        )
    for key in Band_Name_Maps[collection]:
        if Band_Name_Maps[collection][key] == band_name:
            return key


def get_band_indices_kernel(band_index):
    if band_index == "NDVI":
        script = """
            output = nodata;
            if (cldprb < 90.0) {
                if (isValid_REAL(red) && isValid_REAL(nir)) {
                    output = (nir - red) / (nir + red);
                }
            }
        """
    elif band_index == "NBR":
        script = """
            output = nodata;
            if (cldprb < 90.0) {
                if (isValid_REAL(nir) && isValid_REAL(swir2)) {
                    output = (nir - swir2)/(nir + swir2);
                }
            }
        """
    elif band_index == "NDWI":
        script = """
            output = nodata;
            if (isValid_REAL(green) && isValid_REAL(nir)) {
                output = (green - nir)/(green + nir);
            }
        """
    elif band_index == "BUI":
        script = """
            output = nodata;
            if (isValid_REAL(red) && isValid_REAL(nir)) && isValid_REAL(swir1)) {
                output = (swir1 - nir)/(swir1 + nir) - (nir - red) / (nir + red);
            }
        """
    elif band_index == "NDSI" or band_index == "MNDWI":
        script = """
            output = nodata;
            if (isValid_REAL(green) && isValid_REAL(swir1)) {
                output = (green - swir1) / (green + swir1);
            }
        """
    elif band_index == "VSPI":
        script = """
            output = nodata;

            // Calculate VSPI
            REAL a = 0.783939202328;
            REAL b = -318.819789912;
            REAL c = 1.0/(sqrt(a*a+1.0));

            if (landclass >= 2101 && landclass <= 2170 && cldprb < 90.0){
                if (isValid_REAL(redEdge) && isValid_REAL(swir2)){
                    output = c*(swir2-(a*redEdge)-b);
                }
            }
        """
    elif band_index == "RFDI":
        script = """
            output = (vv-vh)/(vv+vh);
        """
    else:
        raise ValueError(f"Band index {band_index} is not yet implemented")

    return script


def divide_chunks(l, n):
    for i in range(0, len(l), n):
        yield l[i : i + n]


def return_proj4(gdal_dataset):
    proj_ref = osr.SpatialReference()
    if hasattr(gdal_dataset, "GetSpatialRef"):
        return gdal_dataset.GetSpatialRef().ExportToProj4()
    else:
        proj_ref.ImportFromWkt(gdal_dataset.GetProjection())
        return proj_ref.ExportToProj4()


def writeRaster(
    out_file_name, in_file, num_bands, dtype=None, compress=False, build_overview=False
):
    """
    write output raster using the structure of the input satellite image with the
    number of bands specified using num_bands
    """
    if isinstance(in_file, str):
        _in_file_handle = gdal.Open(in_file, 0)
    elif isinstance(in_file, gdal.Dataset):
        _in_file_handle = in_file
    if len(out_file_name) > 0:
        if "tif" in pth.basename(out_file_name).split(".")[-1].lower():
            driver = gdal.GetDriverByName("GTiff")
            if build_overview:
                gdal.SetConfigOption("TIFF_USE_OVR", "YES")

        if isinstance(out_file_name, str):
            if pth.exists(out_file_name):
                raise ValueError(
                    "File %s exists, delete it before continuing" % out_file_name
                )
        else:
            raise TypeError("out_file_name should be of type string")
    elif len(out_file_name) == 0:
        driver = gdal.GetDriverByName("MEM")

    if dtype is None:
        _dtype = _in_file_handle.GetRasterBand(1).DataType
    else:
        _dtype = dtype

    if compress:
        out_file_handle = driver.Create(
            out_file_name,
            _in_file_handle.RasterXSize,
            _in_file_handle.RasterYSize,
            num_bands,
            _dtype,
            options=["COMPRESS=DEFLATE"],
        )
    else:
        out_file_handle = driver.Create(
            out_file_name,
            _in_file_handle.RasterXSize,
            _in_file_handle.RasterYSize,
            num_bands,
            _dtype,
        )

    out_file_handle.SetGeoTransform(_in_file_handle.GetGeoTransform())
    if len(_in_file_handle.GetProjection()) > 0:
        out_file_handle.SetProjection(_in_file_handle.GetProjection())
    if isinstance(in_file, str):
        del _in_file_handle
        _in_file_handle = None

    band_out = out_file_handle.GetRasterBand(1)
    band_out.WriteArray(_in_file_handle.GetRasterBand(1).ReadAsArray(), 0, 0)

    return out_file_handle


def compute_band_index(raster_band, cloud_mask, band_index="VSPI", collection=None):
    if band_index not in BAND_INDICES:
        raise ValueError(f"{band_index} is not yet implemented")

    getSolver()
    # create data handler for cloud probability
    cldprb = DataFileHandler(filePath=cloud_mask, backend="gdal")
    cldprb.read()
    cldprb.setProperty("name", "cldprb")
    cldprb.update_time(1)

    if band_index == "VSPI":
        land_class_proj = gdal.Open(pth.join(os.getcwd(), "NSW_FuelType_EPSG3308.tif"))

        # create data handler for land classification
        land_class = DataFileHandler(filePath=land_class_proj, backend="gdal")
        land_class.read()
        land_class.setProperty("name", "landclass")
        land_class.update_time(1)
        land_class_clip = land_class.clip(cldprb)

    script = get_band_indices_kernel(band_index)

    list_of_raster = []
    list_of_raster.append(cldprb)

    df_handler = {}
    for _band in raster_band:
        df_handler[_band] = DataFileHandler(filePath=raster_band[_band], backend="gdal")
        df_handler[_band].read()
        df_handler[_band].setProperty("name", Band_Name_Maps[collection][_band])
        df_handler[_band].update_time(1)
        list_of_raster.append(df_handler[_band])

    if band_index == "VSPI":
        list_of_raster.append(land_class_clip)

    out_file_name = pth.basename(raster_band[_band].GetDescription())
    out_file_name = out_file_name.replace(_band, band_index)
    out_file_name = out_file_name.replace("jp2", "tif")

    out = runScript(
        script,
        list_of_raster,
        output_type=np.float32,
        parameter=RasterCombinationType.Intersection,
    )
    out.setProperty("name", band_index)
    out.setProjectionParameters(list_of_raster[0].getProjectionParameters())
    if collection in ["s2", "s1"]:
        out.write(pth.join(os.getcwd(), "sentinelData", out_file_name), jsonConfig="")
    if collection in ["ls5", "ls7", "ls8"]:
        out.write(pth.join(os.getcwd(), "landsatData", out_file_name), jsonConfig="")


def download_data(file_url, band_list, collection=None):
    file_name = pth.basename(file_url)
    file_dir = file_name.replace(".zip", "")
    if not ON_NCI:
        fs = HTTPFileSystem()
        file_inp = fs.open(file_url)
        zip_file = ZipFile(file_inp)
    else:
        zip_file = ZipFile(file_url)

    if collection is None:
        raise ValueError("collection cannot be None")

    band_file_name = []
    if collection == "s2":
        for item in zip_file.filelist:
            if "GRANULE" in item.filename:
                if "IMG_DATA" in item.filename and item.filename.endswith("jp2"):
                    for _band in band_list:
                        if Band_Resolution[collection][
                            _band
                        ] in item.filename and _band in pth.basename(item.filename):
                            band_file_name.append(item.filename)
                if (
                    "QI_DATA" in item.filename
                    and "CLDPRB" in item.filename
                    and "20m" in item.filename
                ):
                    if item.filename.endswith("jp2"):
                        band_file_name.append(item.filename)
    elif collection == "s1":
        for item in zip_file.filelist:
            if "measurement" in item.filename:
                for _band in band_list:
                    if (
                        f"s1a-iw-grd-{_band}" in item.filename
                        and item.filename.endswith(".tiff")
                    ):
                        band_file_name.append(item.filename)
    else:
        raise ValueError(f"collection {collection} is not yet handled")
    for fileinp in band_file_name:
        zip_file.extract(fileinp, path=os.getcwd())

    for dirpath, dirname, filename in os.walk(fileinp.split(os.sep)[0]):
        if len(filename) > 0:
            for _file in filename:
                if not pth.exists(file_dir):
                    os.mkdir(file_dir)
                shutil.move(pth.join(dirpath, _file), pth.join(file_dir, _file))
    zip_file.close()
    if not ON_NCI:
        fs.clear_instance_cache()
        del fs
    shutil.rmtree(f"{file_dir}.SAFE")
    return band_file_name


def process_collection(collection="s2", data_band=None, band_index=None):
    def process_data(dataset):
        if collection == "s2" or collection == "s1":
            if data_band is not None:
                band = deepcopy(data_band)
            else:
                raise ValueError("data_band cannot be None")

        timestamps = get_date_time(dataset, collection=collection)
        sort_idx = np.argsort(timestamps)
        for idx, i in enumerate(sort_idx, 0):
            logger.info(
                f"Working on {idx}/{len(sort_idx)} time {timestamps[i].strftime('%Y-%m-%dT%H:%M:%S')}"
            )
            if ON_NCI:
                prefix = config["DATA_SOURCE"]["local"]
                file_url = f"{prefix}/{dataset[i]}"
            else:
                prefix = get_file_server(prefix=config["DATA_SOURCE"]["remote"])
                file_url = f"{prefix}/{dataset[i]}"
            file_dir = pth.basename(dataset[i]).replace(".zip", "")
            band_file_name = download_data(file_url, band, collection=collection)
            ds = {}

            for item in band_file_name:
                for _band in band:
                    if _band in item.split(os.sep)[-1]:
                        ds[_band] = gdal.Open(pth.join(file_dir, pth.basename(item)))
                if "CLDPRB" in item.split(os.sep)[-1]:
                    cpi = gdal.Open(pth.join(file_dir, pth.basename(item)))

            if not len(ds.keys()) > 0:
                raise RuntimeError("unable to locate file")
            # compute_band_index(ds, cpi, collection=collection,
            #     band_index=band_index)
            # shutil.rmtree(file_dir)
            sys.exit(1)

    return process_data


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
        prefix = config["DATA_SOURCE"]["local"]
    else:
        prefix = config["DATA_SOURCE"]["remote"]

    if collection == "ls5":
        url = f"{prefix}/xu18/{get_landsat_prefix(collection)}"
    elif collection == "ls7":
        url = f"{prefix}/xu18/{get_landsat_prefix(collection)}"
    elif collection == "ls8":
        url = f"{prefix}/xu18/{get_landsat_prefix(collection)}"

    yyyy = None
    if fnmatch(item.url, f"{url}/???/???/????/catalog.xml"):
        yyyy = int(item.url.replace(f"{url}", "").split("/")[3])
        mm = None
    elif fnmatch(item.url, f"{url}/???/???/????/??/*"):
        yyyy = int(item.url.replace(f"{url}", "").split("/")[3])
        mm = int(item.url.replace(f"{url}", "").split("/")[4])

    if isinstance(item, TDSCatalog):
        for _item in item.catalog_refs:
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

    prefix = get_file_server(config["DATA_SOURCE"]["remote"])
    url = f"{prefix}/{fileName}"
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
        prefix = config["DATA_SOURCE"]["local"]
        url = f"{prefix}/{file_url}"
        with open(url, "r") as finp:
            inp = finp.read()
    else:
        prefix = get_file_server(config["DATA_SOURCE"]["remote"])
        url = f"{prefix}/{file_url}"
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
    yyyy = 2018
    mm = 12
    xmin = 149
    ymax = -30
    xmax = 152
    ymin = -33
    nproc = 1

    data_collection = "s1"
    band_index = "RFDI"
    # band_index = 'NDVI'

    # data_bands = [get_band_ID_from_name("red", data_collection),
    #             get_band_ID_from_name("nir", data_collection)]
    data_bands = ["vv", "vh"]
    bbox = [xmin, ymin, xmax, ymax]

    dataset, timestamps = get_data_collection(
        collection=data_collection, yyyy=yyyy, mm=mm, bbox=bbox
    )

    # with open("list_of_dataset.txt", 'w') as outfile:
    #     for row in dataset:
    #         outfile.write(row)

    if data_collection in ["s1", "s2"]:
        if not pth.exists(pth.join(os.getcwd(), "sentinelData")):
            os.mkdir(pth.join(os.getcwd(), "sentinelData"))
    elif data_collection in ["ls5", "ls7", "ls8"]:
        if not pth.exists(pth.join(os.getcwd(), "landsatData")):
            os.mkdir(pth.join(os.getcwd(), "landsatData"))

    sort_idx = np.argsort(timestamps)
    chunked_dataset = list(
        divide_chunks([dataset[i] for i in sort_idx], int(len(dataset) / nproc))
    )
    chunked_length = sum([len(item) for item in chunked_dataset])

    if chunked_length != len(dataset):
        diff_length = len(dataset) - chunked_length
        for i in range(diff_length):
            idx = sort_idx[i + chunked_length - 1]
            filename = dataset[idx]
    start = time()

    data_processor = process_collection(
        collection=data_collection, data_band=data_bands, band_index=band_index
    )

    if nproc == 1:
        data_processor([dataset[0]])
    else:
        with mp.Pool(processes=nproc) as pool:
            pool.map(data_processor, chunked_dataset)
    end = time()
    logger.info(f"Time taken to process = {end - start}")
