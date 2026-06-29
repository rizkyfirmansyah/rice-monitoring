from __future__ import annotations

from pathlib import Path
from typing import Optional, Tuple

from app.services import config_store

from .paths import RiceMapperPaths


def resolve_optical_source_mode(optical_source: Optional[str] = None) -> str:
    raw = str(optical_source or config_store.get_str("OPTICAL_SOURCE", "auto")).strip().lower()
    if raw in {"hls", "s2"}:
        return raw
    return "auto"


def resolve_optical_stack_paths(
    paths: RiceMapperPaths,
    *,
    year: int,
    optical_source: Optional[str] = None,
) -> Tuple[Path, Path, str]:
    """
    Resolve NDVI/LSWI multi-temporal stack paths for Step-3 prep and phenology.

    Returns (ndvi_stack, lswi_stack, optical_sensor_label).
    """
    mode = resolve_optical_source_mode(optical_source)
    s2_ndvi = paths.s2_valid_values_ndvi(year)
    s2_lswi = paths.s2_valid_values_lswi(year)
    use_s2 = mode == "s2" or (mode == "auto" and s2_ndvi.is_file() and s2_lswi.is_file())
    if use_s2:
        return s2_ndvi, s2_lswi, "Sentinel-2"
    return paths.valid_values_ndvi_cog(year=year), paths.valid_values_lswi_cog(year=year), "HLS"


def infer_optical_source_from_flags(*, s2_l2a_enabled: bool, hls_enabled: bool = True) -> str:
    """Pick default optical source for pipeline steps when not explicitly set."""
    if s2_l2a_enabled and not hls_enabled:
        return "s2"
    if s2_l2a_enabled:
        return "auto"
    return "hls"
