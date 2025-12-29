from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional


def slugify_aoi(values: Iterable[str]) -> str:
    parts = [str(v).strip().replace(" ", "") for v in (values or []) if str(v).strip()]
    return "-".join(parts) if parts else "Tabanan"


@dataclass(frozen=True)
class RiceMapperPaths:
    """
    Centralized path construction for the rice ML pipeline.

    This removes hardcoded paths by anchoring everything to a single `base_dir`
    and a well-defined AOI slug.
    """

    base_dir: str = "/app/data"
    aoi_names: Optional[List[str]] = None  # e.g. ["Tabanan", "Gianyar"]

    @property
    def base(self) -> Path:
        return Path(self.base_dir).resolve()

    @property
    def aoi_slug(self) -> str:
        return slugify_aoi(self.aoi_names or ["Tabanan"])

    @property
    def logs_dir(self) -> Path:
        return self.base / "logs"

    @property
    def boundaries_dir(self) -> Path:
        return self.base / "boundaries"

    @property
    def results_dir(self) -> Path:
        return self.base / "results"

    @property
    def ndvi_dir(self) -> Path:
        return self.base / "ndvi"

    @property
    def lswi_dir(self) -> Path:
        return self.base / "lswi"

    @property
    def imagery_dir(self) -> Path:
        return self.base / "imageries"

    def ensure_dirs(self) -> None:
        for p in (self.logs_dir, self.results_dir, self.ndvi_dir, self.lswi_dir):
            p.mkdir(parents=True, exist_ok=True)






