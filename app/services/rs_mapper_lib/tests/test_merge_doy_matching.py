"""Unit tests for HLS filename DOY parsing and merge window matching (no rasterio)."""
from pathlib import Path

from app.services.rs_mapper_lib.merge import MergeService, _parse_hls_yyyyddd_from_name


def test_parse_hls_yyyyddd_tileless_and_tiled():
    assert _parse_hls_yyyyddd_from_name("HLS.S30.2026001.v2.0.LSWI.tif") == (2026, 1)
    assert _parse_hls_yyyyddd_from_name("HLS.S30.T53RTN.2026021T021941.v2.0.LSWI.tif") == (2026, 21)


def test_get_files_30day_windows(tmp_path):
    svc = MergeService()
    root = tmp_path / "data"
    (root / "S30" / "2026").mkdir(parents=True)
    for name in (
        "HLS.S30.2026001.v2.0.LSWI.tif",
        "HLS.S30.2026004.v2.0.LSWI.tif",
        "HLS.S30.2026024.v2.0.LSWI.tif",
    ):
        (root / "S30" / "2026" / name).write_bytes(b"x")

    early = svc._get_files(
        doy=0, workdir=str(root), year=2026, frequency=30, overlap=False, index="LSWI", sensor="S30"
    )
    late = svc._get_files(
        doy=240, workdir=str(root), year=2026, frequency=30, overlap=False, index="LSWI", sensor="S30"
    )
    assert len(early) == 3
    assert len(late) == 0
