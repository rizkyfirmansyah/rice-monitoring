from __future__ import annotations

PHENOLOGY_CLASSES = {
    0: "non-rice or nodata",
    1: "flooded",
    2: "vegetative",
    3: "generative",
    4: "harvest",
    5: "fallow",
}

PHENOLOGY_CLASS_NAMES = {
    1: "flooded",
    2: "vegetative",
    3: "generative",
    4: "harvest",
    5: "fallow",
}

# XGBoost uses 0-based class indices; maps back to PHENOLOGY_CLASSES keys.
XGB_CLASS_TO_STAGE = {i: k for i, k in enumerate(sorted(PHENOLOGY_CLASS_NAMES.keys()))}
STAGE_TO_XGB_CLASS = {v: k for k, v in XGB_CLASS_TO_STAGE.items()}

TEMPORAL_FEATURE_COLUMNS = [
    "ndvi_min",
    "ndvi_max",
    "ndvi_mean",
    "ndvi_amplitude",
    "lswi_min",
    "lswi_max",
    "ndvi_slope",
    "lswi_slope",
    "vv_min",
    "vv_max",
    "vh_min",
    "vh_max",
    "vv_vh_ratio_mean",
    "vv_slope",
    "vh_slope",
    "ndvi_peak_date_ord",
    "flood_date_ord",
    "harvest_date_ord",
    "observation_count",
]
