import atexit
import time
from functools import partial
import logging
import os
import os.path as pth
import re
import shlex
import shutil
import subprocess as subp
import tempfile
import urllib
import urllib.parse
import uuid
from datetime import datetime
from pathlib import Path
from typing import List, Tuple

import fsspec
import netCDF4 as nc
import numpy as np
import paramiko
import requests
import shapely
from fsspec.generic import GenericFileSystem
from fsspec.implementations.http import HTTPFileSystem
from shapely import Geometry
from shapely.geometry import LineString, box
from siphon.catalog import CatalogRef, TDSCatalog

from .config.config import config


def delete_file(filename: str):
    if Path(filename).exists():
        os.remove(filename)


def get_server_status(server_path: str) -> bool:
    ## See the original code from https://github.com/csiro/sentinel_toolkit/blob/main/sentinel_toolkit/common.py#L49
    try:
        parsed = urllib.parse.urlsplit(server_path)
        newpath = f"{parsed.scheme}://{parsed.hostname}"
        rc = requests.get(newpath, allow_redirects=True, timeout=15)
        return int(rc.status_code) < 400
    except Exception as e:
        return False

def close_ssh_client(ssh_client: paramiko.SSHClient):
    try:
        ssh_client.get_transport()
        ssh_client.close()
    except Exception as e:
        pass

def get_ssh_client(server_path: str, **kwargs) -> paramiko.SSHClient:
    try:
        logging.info(f"Connecting to SSH server: {server_path}")
        logging.info(f"Username: {kwargs.get('username')}, Key: {kwargs.get('key_filename')}")
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(
            server_path,
            username=kwargs.get("username", None),
            key_filename=kwargs.get("key_filename", None),
        )
        atexit.register(partial(close_ssh_client, client))
        return client
    except Exception as e:
        raise RuntimeError(f"Failed to connect to SSH server: {server_path}") from e

def get_landsat_prefix(collection: str) -> str:
    if collection == "ls5":
        prefix = "ga_ls5t_ard_3"
    elif collection == "ls7":
        prefix = "ga_ls7e_ard_3"
    elif collection == "ls8":
        prefix = "ga_ls8c_ard_3"
    return prefix


def get_distance(inp_bounds: List[float], bbox: List[float]) -> float:
    """_summary_

    Args:
        inp_bounds (List[float]): _description_
        bbox (List[float]): _description_

    Returns:
        float: _description_
    """
    inp_centroid = [
        (inp_bounds[0] + inp_bounds[1]) / 2,
        (inp_bounds[2] + inp_bounds[3]) / 2,
    ]
    bbox_centroid = [(bbox[0] + bbox[1]) / 2, (bbox[2] + bbox[3]) / 2]
    out = np.sqrt(
        (inp_centroid[0] - bbox_centroid[0]) ** 2
        + (inp_centroid[1] - bbox_centroid[1]) ** 2
    )
    return out


def get_bounds(inp_str: str, collection: str) -> Tuple[float]:
    if collection in ["s2", "s1"]:
        parsed_values = re.search(
            "(\\d{2})(\\w{1})(\\d{3})(\\w{1})-(\\d{2})(\\w{1})(\\d{3})(\\w{1})", inp_str
        )
        (
            lat_min,
            min_hemisphere_y,
            lon_min,
            min_hemisphere_x,
            lat_max,
            max_hemisphere_y,
            lon_max,
            max_hemisphere_x,
        ) = parsed_values.groups()

        lon_min = -1 * int(lon_min) if min_hemisphere_x == "W" else int(lon_min)
        lon_max = -1 * int(lon_max) if max_hemisphere_x == "W" else int(lon_max)
        lat_min = -1 * int(lat_min) if min_hemisphere_y == "S" else int(lat_min)
        lat_max = -1 * int(lat_max) if max_hemisphere_y == "S" else int(lat_max)
    elif collection in ["ls5", "ls7", "ls8"]:
        lat_min = float(inp_str.split("_")[0])
        lat_max = float(inp_str.split("_")[1])
        lon_min = np.nan
        lon_max = np.nan
    return lon_min, lon_max, lat_min, lat_max


def get_landsat_datasets(catalog: CatalogRef, yyyy: int, mm: int) -> List[str]:
    obj = catalog.follow()
    out_files = []
    for year in obj.catalog_refs:
        if year.name == f"{yyyy:04d}":
            year_catalog: TDSCatalog = year.follow()
            for month in year_catalog.catalog_refs:
                if month.name == f"{mm:02d}":
                    month_catalog: TDSCatalog = month.follow()
                    out_files += month_catalog.datasets
    return out_files


def prune_landsat(inplist: List[str], bbox: List[float]) -> List[str]:
    out = []
    bounding_box = box(*bbox)
    for item in inplist:
        bounds = list(get_tile_bounds(item).bounds)
        if bounding_box.intersects(box(*bounds)):
            out.append(item)
    return out


def check_intersection(bbox: List[float], y1: float, y2: float) -> bool:
    bounding_box = box(*bbox)

    x_mid = (bbox[0] + bbox[2]) / 2

    line_segment = LineString([(x_mid, y1), (x_mid, y2)])
    return bounding_box.intersects(line_segment)


def get_tile_bounds(file_url: str) -> Geometry:
    prefix = str(config["DATA_SOURCE"]["remote"])
    # uncomment this as the original code has been commented
    # https://github.com/csiro/sentinel_toolkit/blob/main/sentinel_toolkit/common.py#L178
    # if "/thredds/catalog" in prefix:
    #     prefix = prefix.replace("/thredds/catalog", "/thredds/dodsC")
    # if not prefix.endswith("/"):
    #     prefix = prefix + "/"

    with nc.Dataset(pth.join(prefix, file_url)) as file_handle:
        geo_bounds = file_handle.getncattr("geospatial_bounds")
    return shapely.wkt.loads(geo_bounds)


def get_date_time(filelist: List[str], collection: str = None) -> List[str]:
    out_times = []
    for item in filelist:
        if len(item) > 1:
            if collection == "s2":
                dt_str = pth.basename(item).split(".")[0].split("_")[-1]
            elif collection == "s1":
                dt_str = pth.basename(item).split(".")[0].split("_")[5]
            elif collection in ["ls5", "ls7", "ls8"]:
                prefix = str(config["DATA_SOURCE"]["remote"])
                # uncomment this as the original code has been commented
                # https://github.com/csiro/sentinel_toolkit/blob/main/sentinel_toolkit/common.py#L198
                # if "/thredds/catalog" in prefix:
                #     prefix = prefix.replace("/thredds/catalog", "/thredds/dodsC")
                with nc.Dataset(pth.join(prefix, item)) as inpfile:
                    dt_str = nc.num2date(
                        inpfile.variables["time"][:],
                        units=inpfile.variables["time"].units,
                    )
            if isinstance(dt_str, str):
                out_times.append(datetime.strptime(dt_str, "%Y%m%dT%H%M%S"))
            elif isinstance(dt_str, datetime):
                out_times.append(dt_str)
    return out_times


def prune_data_sets(filelist: List[str]) -> List[str]:
    out_list = []
    for file_name in filelist:
        if file_name.endswith("zip"):
            out_list.append(file_name)
    return out_list


def get_file_server(thredds_base: str) -> str:
    """swap opendap path to http path

    Args:
        thredds_base (str): opendap path

    Returns:
        str: http path
    """
    out = re.sub("catalog\\/catalogs", "fileServer", thredds_base)
    return out


def fetch_files_ssh(
    ssh_client: paramiko.SSHClient, remotepath: List[str], localpath: List[str]
) -> bool:
    try:
        sftp = ssh_client.open_sftp()
        for fin, fout in zip(remotepath, localpath):
            sftp.get(fin, fout)
        sftp.close()
        return True
    except Exception as e:
        logging.debug("Unable to fetch file over sftp")
        return False


def fetch_file(filepath: str, filename: str, **kwargs) -> bool:
    """Download file from filepath to filename. Idempotent: skips if target already
    exists with size > 0. Uses a per-file lock so only one process downloads a given
    file at a time (avoids duplicate .part downloads when same product is queued twice
    or two jobs run concurrently).
    """
    try:
        # Idempotent: if target already exists and is non-empty, skip (e.g. another worker finished first)
        p = Path(filename)
        if p.exists() and p.stat().st_size > 0:
            return True

        # create a parent directory before download
        p.parent.mkdir(parents=True, exist_ok=True)

        # If a pre-authenticated session is provided (e.g., s3fs), defer to it.
        if kwargs and "session" in kwargs and kwargs["session"] is not None:
            fs = kwargs["session"]
            fs.get(filepath, filename)
            return Path(filename).exists()

        # Per-file lock: avoid two processes/workers downloading the same file in parallel (duplicate .part files)
        lock_path = f"{filename}.download_lock"
        lock_acquired = False
        for attempt in range(60):  # wait up to ~60s for another download to finish
            try:
                fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                os.close(fd)
                lock_acquired = True
                break
            except FileExistsError:
                time.sleep(1)
                if p.exists() and p.stat().st_size > 0:
                    return True
            except Exception:
                break
        if not lock_acquired:
            if p.exists() and p.stat().st_size > 0:
                return True
            # proceed without lock to avoid deadlock if a previous run left a stale lock

        try:
            # Generic HTTP/HTTPS fetch via fsspec; write atomically to a .part.<uuid> then replace
            tmp = f"{filename}.part.{uuid.uuid4().hex}"
            with fsspec.open(filepath, "rb") as src, open(tmp, "wb") as dst:
                shutil.copyfileobj(src, dst, length=8 * 1024 * 1024)  # 8 MB chunks
            os.replace(tmp, filename)
            return Path(filename).exists() and Path(filename).stat().st_size > 0
        finally:
            try:
                Path(lock_path).unlink(missing_ok=True)
            except Exception:
                pass
    except Exception as e:
        logging.exception("Failure in downloading file")
        try:
            Path(f"{filename}.download_lock").unlink(missing_ok=True)
        except Exception:
            pass
        try:
            for part in Path(filename).parent.glob(Path(filename).name + ".part.*"):
                part.unlink(missing_ok=True)
        except Exception:
            pass
        return False


def convert_to_COG(inpfile: str) -> bool:
    """
    Normalize a GeoTIFF to COG in-place.

    SNAP S1 exports often carry Photometric/ExtraSamples tag quirks that make
    direct COG conversion or GDAL warp fail even when ``gdalinfo`` looks fine.
    We first rewrite to a clean GeoTIFF, then emit COG.

    Returns True on success, False on failure, and logs GDAL stderr/stdout
    for easier diagnosis.
    """
    from app.services.rs_mapper_lib.s1_validate import repair_snap_s1_geotiff

    inp = Path(inpfile)
    repair_tmp = Path(tempfile.gettempdir(), f"{uuid.uuid4()}_s1_repair.tif")
    out_tmp_file: Path = Path(tempfile.gettempdir(), f"{uuid.uuid4()}.tif")
    try:
        ok, repair_err = repair_snap_s1_geotiff(inp, repair_tmp)
        if not ok:
            logging.error(
                "convert_to_COG repair failed input=%s stderr=%s",
                inpfile,
                repair_err,
            )
            return False

        src = str(repair_tmp.absolute())
        dst = str(out_tmp_file.absolute())
        cmd = (
            "gdal_translate -of COG -co COMPRESS=DEFLATE -co BLOCKSIZE=256 "
            f"{shlex.quote(src)} {shlex.quote(dst)}"
        )
        proc = subp.run(
            shlex.split(cmd),
            stdout=subp.PIPE,
            stderr=subp.PIPE,
            text=True,
        )
        if proc.returncode != 0:
            logging.error(
                "convert_to_COG failed rc=%s input=%s stderr=%s stdout=%s",
                proc.returncode,
                inpfile,
                (proc.stderr or "").strip(),
                (proc.stdout or "").strip(),
            )
            return False
        if not out_tmp_file.exists() or out_tmp_file.stat().st_size <= 0:
            logging.error("convert_to_COG produced empty output: %s", out_tmp_file)
            return False
        shutil.move(out_tmp_file, inpfile)
        return True
    except Exception as e:
        logging.exception("convert_to_COG exception for %s: %s", inpfile, e)
        return False
    finally:
        for tmp in (repair_tmp, out_tmp_file):
            try:
                if tmp.exists():
                    tmp.unlink(missing_ok=True)
            except Exception:
                pass
