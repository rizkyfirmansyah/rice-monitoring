from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin

from app.services.rs_mapper_lib.s1_validate import (
    resolve_s1_vv_vh_bands,
    validate_s1_geotiff_readable,
)


def test_validate_s1_geotiff_readable_ok(tmp_path: Path) -> None:
    path = tmp_path / "S1A_IW_GRDH_1SDV_20260421T104938.tif"
    data = np.zeros((2, 64, 64), dtype=np.float32)
    profile = {
        "driver": "GTiff",
        "height": 64,
        "width": 64,
        "count": 2,
        "dtype": "float32",
        "crs": "EPSG:4326",
        "transform": from_origin(115.0, -8.5, 0.001, 0.001),
        "tiled": True,
        "blockxsize": 32,
        "blockysize": 32,
    }
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(data)

    ok, reason = validate_s1_geotiff_readable(path)
    assert ok, reason


def test_validate_s1_geotiff_readable_rejects_missing_file(tmp_path: Path) -> None:
    ok, reason = validate_s1_geotiff_readable(tmp_path / "missing.tif")
    assert not ok
    assert "not found" in reason


def test_resolve_s1_vv_vh_bands_from_snap_descriptions() -> None:
    vv, vh = resolve_s1_vv_vh_bands(["VV", "VH"])
    assert (vv, vh) == (1, 2)


def test_resolve_s1_vv_vh_bands_legacy_order() -> None:
    vv, vh = resolve_s1_vv_vh_bands(["VH", "VV"])
    assert (vv, vh) == (2, 1)
