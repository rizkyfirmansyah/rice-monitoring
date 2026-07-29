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

    Canonical layout under BALI_BASE_DIR (/app/data):
    - boundaries/   AOI templates, DEM, labels, admin vectors
    - intermediary/ Step 1–4 working data (downloads, mosaics, indices, S1/S2 stacks)
    - results/      inference / phenology outputs and run shards
    - reference/    stable models, pairs index, district fractions, training samples
    - logs/
    """

    base_dir: str = "/app/data"
    aoi_names: Optional[List[str]] = None  # e.g. ["Tabanan"] or ["Karang Asem"]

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
    def intermediary_dir(self) -> Path:
        """Step 1–4 working tree (downloads, mosaics, NDVI/LSWI, S1/S2 stacks)."""
        return self.base / "intermediary"

    @property
    def reference_dir(self) -> Path:
        """Stable reference assets (models, pairs index, district fractions, samples)."""
        return self.base / "reference"

    @property
    def dem_dir(self) -> Path:
        """DEM and slope outputs: bali_elev_slope_utm32750_on_template.tif, {aoi}_elev_slope.parquet."""
        return self.boundaries_dir / "dem"

    @property
    def data_dir(self) -> Path:
        """
        Training / shared parquet root (s1_pixels_by_gridid.parquet).

        Canonical: reference/. Legacy fallback: base/data/.
        """
        modern = self.reference_dir
        legacy = self.base / "data"
        if modern.exists() or not legacy.exists():
            return modern
        return legacy

    @property
    def training_dir(self) -> Path:
        """Labelled training samples (shapefiles). Canonical: reference/training."""
        modern = self.reference_dir / "training"
        legacy = self.base / "training"
        if modern.exists() or not legacy.exists():
            return modern
        return legacy

    @property
    def training_plot_dir(self) -> Path:
        """Directory containing season training shapefiles."""
        return self.data_dir / "1st_and_2nd_season_plot"

    @property
    def season1_training_shp(self) -> Path:
        return self.training_plot_dir / "1st_season_grid.shp"

    @property
    def season2_training_shp(self) -> Path:
        return self.training_plot_dir / "2nd_season_grid.shp"

    @property
    def season1_training_tif(self) -> Path:
        """Season-1 label raster aligned to 10m template."""
        return self.boundaries_dir / "1st_season_10m.tif"

    @property
    def season2_training_tif(self) -> Path:
        """Season-2 label raster aligned to 10m template."""
        return self.boundaries_dir / "2nd_season_10m.tif"

    @property
    def template_tif(self) -> Path:
        """Bali 10-m grid template (from submit_reproject_to_Bali_grid.sh)."""
        return self.boundaries_dir / "bali_10m_template.tif"

    @property
    def results_dir(self) -> Path:
        return self.base / "results"

    @property
    def model_dir(self) -> Path:
        """XGB model directory. Canonical: reference/model. Legacy: results/model."""
        modern = self.reference_dir / "model"
        legacy = self.results_dir / "model"
        if modern.exists() or not legacy.exists():
            return modern
        return legacy

    @property
    def models_v4_dir(self) -> Path:
        modern = self.reference_dir / "models_v4"
        legacy = self.results_dir / "models_v4"
        if modern.exists() or not legacy.exists():
            return modern
        return legacy

    def _intermediary_or_legacy(self, name: str) -> Path:
        modern = self.intermediary_dir / name
        legacy = self.base / name
        if modern.exists() or not legacy.exists():
            return modern
        return legacy

    @property
    def ndvi_dir(self) -> Path:
        return self._intermediary_or_legacy("ndvi")

    @property
    def lswi_dir(self) -> Path:
        return self._intermediary_or_legacy("lswi")

    @property
    def imagery_dir(self) -> Path:
        return self._intermediary_or_legacy("imageries")

    @property
    def sentinel_downloads_dir(self) -> Path:
        return self._intermediary_or_legacy("sentinel_downloads")

    @property
    def s1a_dir(self) -> Path:
        return self._intermediary_or_legacy("S1A")

    # ---------- Inference prep outputs (WRI layout) ----------
    @property
    def elev_slope_template_tif(self) -> Path:
        """Full Bali DEM+slope on template (training and inference)."""
        return self.dem_dir / "bali_elev_slope_utm32750_on_template.tif"

    @property
    def elev_slope_inference_parquet(self) -> Path:
        """Per-AOI elevation/slope parquet for inference (main_DEM.py --inference)."""
        return self.dem_dir / f"{self.aoi_slug}_elev_slope.parquet"

    @property
    def ndvi_inference_parquet(self) -> Path:
        """NDVI parquet for inference. WRI uses ndvi/_ndvi.parquet or per-AOI."""
        return self.ndvi_dir / f"{self.aoi_slug}_ndvi.parquet"

    @property
    def ndvi_template_tif(self) -> Path:
        """Full Bali NDVI stack on template (main_ndvi.py output)."""
        return self.ndvi_dir / "bali_ndvi_utm32750_on_template.tif"

    @property
    def lswi_template_tif(self) -> Path:
        """Full Bali LSWI stack on template (main_lswi.py output)."""
        return self.lswi_dir / "bali_lswi_utm32750_on_template.tif"

    @property
    def lswi_inference_parquet(self) -> Path:
        """LSWI parquet for inference. WRI uses lswi/_lswi.parquet or per-AOI."""
        return self.lswi_dir / f"{self.aoi_slug}_lswi.parquet"

    @property
    def s1_pixels_dataset_dir(self) -> Path:
        """Per-pixel VV/VH dataset for AOI (run_one_pairs.py output)."""
        return self.results_dir / f"s1_pixels_{self.aoi_slug}_ds"

    @property
    def id_slices_dir(self) -> Path:
        """build_id_slices.py output directory."""
        return self.results_dir / f"id_slices_{self.aoi_slug}"

    @property
    def ts_shards_dir(self) -> Path:
        """run_timeseries_slices.py output directory."""
        return self.results_dir / f"{self.aoi_slug}_ts_12d_sg_shards"

    @property
    def infer_shards_dir(self) -> Path:
        """run_inference_slice output directory."""
        return self.results_dir / f"{self.aoi_slug}_infer_shards"

    @property
    def pairs_index_csv(self) -> Path:
        """AOI-scoped VV/VH pair index CSV under reference/."""
        modern = self.reference_dir / f"pairs_index_{self.aoi_slug}.csv"
        legacy = self.results_dir / f"pairs_index_{self.aoi_slug}.csv"
        if modern.exists() or not legacy.exists():
            return modern
        return legacy

    @property
    def inference_out_dir(self) -> Path:
        """merge_inference_to_tif output directory (final GeoTIFFs)."""
        return self.results_dir / "inference"

    @property
    def phenology_dir(self) -> Path:
        return self.results_dir / "phenology"

    def phenology_aoi_output(self, name: str, *, out_dir: Optional[Path] = None) -> Path:
        """AOI-scoped phenology artifact path so parallel AOI runs do not overwrite each other."""
        root = Path(out_dir) if out_dir is not None else self.phenology_dir
        return root / f"{self.aoi_slug}_{name}"

    @property
    def phenology_profiles_parquet(self) -> Path:
        return self.phenology_aoi_output("phenology_profiles.parquet")

    @property
    def phenology_timeseries_gpkg(self) -> Path:
        return self.phenology_aoi_output("phenology_timeseries.gpkg")

    @property
    def phenology_image_provenance_parquet(self) -> Path:
        return self.phenology_aoi_output("image_provenance.parquet")

    @property
    def phenology_model_joblib(self) -> Path:
        return self.phenology_dir / f"{self.aoi_slug}_phenology_xgb.joblib"

    @property
    def mosaic_imageries_root(self) -> Path:
        """Root of Step-2 merged HLS rasters (VALID_VALUES_DATA_DIR or intermediary/mosaic_imageries/)."""
        from app.services import config_store

        raw = config_store.get_str("VALID_VALUES_DATA_DIR", "").strip()
        if raw:
            p = Path(raw)
            return p if p.is_absolute() else self.base / p
        return self._intermediary_or_legacy("mosaic_imageries")

    def hls_merged_dir(
        self,
        *,
        year: Optional[int] = None,
        frequency_days: Optional[int] = None,
    ) -> Path:
        """
        Step-2 merge output directory for HLS DOY-window rasters.

        Layout: mosaic_imageries/{frequency}day/{year}/merged_*_doy*.tif
        Used by phenology to map NDVI/LSWI band indices to acquisition dates.
        """
        from app.services import config_store

        yr = int(year if year is not None else config_store.get_int("DATA_YEAR", 2024))
        freq = int(
            frequency_days
            if frequency_days is not None
            else config_store.get_int("VALID_VALUES_FREQUENCY", 30)
        )
        return self.mosaic_imageries_root / f"{freq}day" / str(yr)

    def valid_values_ndvi_cog(self, *, year: Optional[int] = None) -> Path:
        from app.services import config_store

        yr = int(year if year is not None else config_store.get_int("DATA_YEAR", 2024))
        return self.ndvi_dir / f"valid_values_NDVI_{yr}_COG.tif"

    def valid_values_lswi_cog(self, *, year: Optional[int] = None) -> Path:
        from app.services import config_store

        yr = int(year if year is not None else config_store.get_int("DATA_YEAR", 2024))
        return self.lswi_dir / f"valid_values_LSWI_{yr}_COG.tif"

    def s2_l2a_root(self, year: int) -> Path:
        return self._intermediary_or_legacy("s2_l2a_ndvi") / str(int(year))

    def s2_aoi_dir(self, year: int) -> Path:
        return self.s2_l2a_root(year) / self.aoi_slug

    def s2_scenes_dir(self, year: int) -> Path:
        return self.s2_aoi_dir(year) / "scenes"

    def s2_valid_values_ndvi(self, year: int) -> Path:
        return self.s2_aoi_dir(year) / f"valid_values_NDVI_{int(year)}.tif"

    def s2_valid_values_lswi(self, year: int) -> Path:
        return self.s2_aoi_dir(year) / f"valid_values_LSWI_{int(year)}.tif"

    def ensure_dirs(self) -> None:
        for p in (
            self.logs_dir,
            self.results_dir,
            self.intermediary_dir,
            self.reference_dir,
            self.ndvi_dir,
            self.lswi_dir,
            self.boundaries_dir,
            self.dem_dir,
            self.data_dir,
            self.training_dir,
            self.model_dir,
            self.inference_out_dir,
            self.phenology_dir,
        ):
            p.mkdir(parents=True, exist_ok=True)
