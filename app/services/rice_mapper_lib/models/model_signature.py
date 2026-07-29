"""
Deterministic model identity for per-pipeline / per-parameter XGBoost artifacts.

Models are stored as: results/models_v4/xgb_rice_model_{aoi_slug}_{model_key}.joblib
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional


def _json_default(obj: Any) -> str:
    return str(obj)


def build_training_signature(
    *,
    aoi_names: List[str],
    data_year: int,
    rs_preprocessing_config: Optional[Dict[str, Any]] = None,
    label_col: str = "label",
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Stable, JSON-serializable dict used to derive model_key.
    """
    cleaned = [str(x).strip() for x in (aoi_names or []) if str(x).strip()]
    if not cleaned:
        cleaned = ["Tabanan"]
    aoi_part: Any = cleaned[0] if len(cleaned) == 1 else sorted(cleaned)

    rs: Dict[str, Any] = {}
    if rs_preprocessing_config:
        for k in (
            "year",
            "years",
            "months",
            "YEARS",
            "MONTHS",
            "sensor",
            "index",
            "collections",
            "option",
            "bounds",
            "time_bounds",
            "workdir",
            "path",
        ):
            if k in rs_preprocessing_config and rs_preprocessing_config[k] is not None:
                rs[k] = rs_preprocessing_config[k]

    sig: Dict[str, Any] = {
        "aoi": aoi_part,
        "data_year": int(data_year),
        "label_col": str(label_col or "label"),
        "rs_preprocessing": rs,
    }
    if extra:
        sig["extra"] = extra
    return sig


def compute_model_key(signature: Dict[str, Any]) -> str:
    payload = json.dumps(signature, sort_keys=True, separators=(",", ":"), default=_json_default)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def keyed_model_filename(aoi_slug: str, model_key: str) -> str:
    return f"xgb_rice_model_{aoi_slug}_{model_key}.joblib"


def keyed_model_path(models_root: Path, aoi_slug: str, model_key: str) -> Path:
    """
    Resolve keyed model path under models_v4/.

    ``models_root`` may be the models_v4 directory itself, or its parent
    (reference/ or legacy results/).
    """
    root = Path(models_root)
    out_dir = root if root.name == "models_v4" else root / "models_v4"
    return out_dir / keyed_model_filename(aoi_slug, model_key)
