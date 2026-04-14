"""
prepare_pairs.py logic for rice_mapper_lib.

Builds AOI-scoped results/pairs_index_<AOI>.csv by matching VV/VH GeoTIFFs into date pairs.
"""

from __future__ import annotations

import re
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from .paths import RiceMapperPaths
from app.services import config_store

std_logger = logging.getLogger(__name__)


_PAIR_KEY_RE = re.compile(r"^(?P<stem>.*?)(?:_VV|_VH)?\.tif$", re.IGNORECASE)
_DATE_RE_1 = re.compile(r"(20\d{2}-\d{2}-\d{2})")
_DATE_RE_2 = re.compile(r"(20\d{2})(\d{2})(\d{2})")


def _pair_key_from_name(name: str) -> str:
    base = Path(name).name
    m = _PAIR_KEY_RE.match(base)
    return m.group("stem") if m else Path(base).stem


def _extract_date_from_text(text: str) -> Optional[pd.Timestamp]:
    m1 = _DATE_RE_1.search(text)
    if m1:
        try:
            return pd.to_datetime(m1.group(1), format="%Y-%m-%d")
        except Exception:
            pass
    m2 = _DATE_RE_2.search(text)
    if m2:
        try:
            return pd.to_datetime(f"{m2.group(1)}-{m2.group(2)}-{m2.group(3)}", format="%Y-%m-%d")
        except Exception:
            pass
    return None


@dataclass(frozen=True)
class PreparePairsConfig:
    paths: RiceMapperPaths
    s1_dir: Optional[str] = None
    vv_dir: Optional[str] = None
    vh_dir: Optional[str] = None
    out_pairs_csv: Optional[str] = None
    skip_if_exists: bool = True


def prepare_pairs(*, cfg: PreparePairsConfig, logger: Optional[Any] = None) -> Dict[str, Any]:
    """
    Match VV and VH into pair rows and write pairs_index_<AOI>.csv.

    Output columns:
      index,pair_key,date,vv_path,vh_path
    """
    log = logger or std_logger
    paths = cfg.paths
    paths.ensure_dirs()

    s1_dir = (
        Path(cfg.s1_dir)
        if cfg.s1_dir
        else Path(config_store.get_str("BALI_S1_DIR", str(paths.base / "S1A" / "2024_utm_grid_template")))
    )
    vv_dir = Path(cfg.vv_dir) if cfg.vv_dir else Path(config_store.get_str("BALI_VV_DIR", str(s1_dir / "VV")))
    vh_dir = Path(cfg.vh_dir) if cfg.vh_dir else Path(config_store.get_str("BALI_VH_DIR", str(s1_dir / "VH")))
    out_csv = Path(cfg.out_pairs_csv) if cfg.out_pairs_csv else None
    if out_csv is None:
        env_pairs = config_store.get_str("BALI_PAIRS_CSV", "")
        out_csv = Path(env_pairs) if env_pairs.strip() else paths.pairs_index_csv

    if bool(cfg.skip_if_exists) and out_csv.exists():
        try:
            existing = pd.read_csv(out_csv)
            if not existing.empty:
                vv_ok = "vv_path" in existing.columns
                vh_ok = "vh_path" in existing.columns
                if vv_ok and vh_ok:
                    vv_exists = existing["vv_path"].astype(str).map(lambda p: Path(p).exists())
                    vh_exists = existing["vh_path"].astype(str).map(lambda p: Path(p).exists())
                    vv_root = vv_dir.resolve()
                    vh_root = vh_dir.resolve()
                    vv_in_root = existing["vv_path"].astype(str).map(
                        lambda p: str(Path(p).resolve()).startswith(str(vv_root))
                    )
                    vh_in_root = existing["vh_path"].astype(str).map(
                        lambda p: str(Path(p).resolve()).startswith(str(vh_root))
                    )
                    valid_mask = vv_exists & vh_exists & vv_in_root & vh_in_root
                    if bool(valid_mask.all()):
                        log.info(
                            f"[rice_mapper_lib] prepare_pairs: existing valid pairs file found at {out_csv}; "
                            "skipping rebuild (skip_if_exists=true)."
                        )
                        return {"pairs_csv": str(out_csv), "rows": int(len(existing)), "vv_files": None, "vh_files": None, "skipped": True}
                    missing = int((~valid_mask).sum())
                    log.warning(
                        f"[rice_mapper_lib] prepare_pairs: existing pairs file has {missing} stale/mismatched rows "
                        f"(expected VV root={vv_root}, VH root={vh_root}); rebuilding."
                    )
                else:
                    log.warning(
                        f"[rice_mapper_lib] prepare_pairs: existing pairs file missing vv_path/vh_path columns; rebuilding."
                    )
        except Exception:
            # If existing file is unreadable, proceed to rebuild.
            pass

    if not vv_dir.exists():
        raise FileNotFoundError(f"VV directory not found: {vv_dir}")
    if not vh_dir.exists():
        raise FileNotFoundError(f"VH directory not found: {vh_dir}")

    vv_files = sorted(vv_dir.glob("*.tif"))
    vh_files = sorted(vh_dir.glob("*.tif"))
    if not vv_files or not vh_files:
        raise FileNotFoundError(f"No tif files found in VV/VH directories: {vv_dir}, {vh_dir}")

    vh_by_key = {_pair_key_from_name(p.name): p for p in vh_files}
    rows: List[Dict[str, Any]] = []
    for vv in vv_files:
        key = _pair_key_from_name(vv.name)
        vh = vh_by_key.get(key)
        if vh is None:
            continue
        dt = _extract_date_from_text(key) or _extract_date_from_text(vv.name) or _extract_date_from_text(vh.name)
        rows.append(
            {
                "pair_key": key,
                "date": dt.strftime("%Y-%m-%d") if dt is not None else "",
                "vv_path": str(vv),
                "vh_path": str(vh),
            }
        )

    if not rows:
        raise RuntimeError("No VV/VH matched pairs found.")

    df = pd.DataFrame(rows).sort_values(by=["date", "pair_key"]).reset_index(drop=True)
    df.insert(0, "index", df.index.astype(int))

    out_csv.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out_csv, index=False)

    log.info(f"[rice_mapper_lib] prepare_pairs: wrote {out_csv} rows={len(df)} from VV={len(vv_files)} VH={len(vh_files)}")
    return {"pairs_csv": str(out_csv), "rows": int(len(df)), "vv_files": len(vv_files), "vh_files": len(vh_files)}

