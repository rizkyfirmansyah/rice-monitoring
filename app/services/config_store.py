"""
This module maintains an in-process cache without needing a DB session parameter.
"""

from __future__ import annotations

from dataclasses import dataclass
from threading import RLock
from typing import Any, Dict, Optional

import os


_LOCK = RLock()
_RAW: Dict[str, str] = {}
_RESOLVED: Dict[str, str] = {}


def _resolve(mapping: Dict[str, str]) -> Dict[str, str]:
    try:
        from app.services.config_resolver import resolve_templates

        return resolve_templates(mapping)
    except Exception:
        return mapping


def refresh(*, db_session: Optional[Any] = None) -> Dict[str, str]:
    """
    Refresh cache from DB (preferred) + current process environ (fallback).

    - If `db_session` is provided, it is used.
    - Otherwise, we try to create a SessionLocal from app.database (best-effort).
    """
    rows: Dict[str, str] = {}

    def _load_rows(sess: Any) -> None:
        nonlocal rows
        from app.database import ConfigVar  # local import to avoid cycles

        rs = sess.query(ConfigVar).all()
        for r in rs:
            if not getattr(r, "key", None):
                continue
            rows[str(r.key)] = "" if r.value is None else str(r.value)

    if db_session is not None:
        try:
            _load_rows(db_session)
        except Exception:
            rows = {}
    else:
        try:
            from app.database import SessionLocal  # type: ignore

            if SessionLocal is not None:
                s = SessionLocal()
                try:
                    _load_rows(s)
                finally:
                    s.close()
        except Exception:
            rows = {}

    # Merge: DB overrides environ, but we keep environ entries for non-DB settings.
    merged = {k: str(v) for k, v in os.environ.items()}
    merged.update(rows)
    resolved = _resolve(dict(merged))

    with _LOCK:
        _RAW.clear()
        _RAW.update(rows)
        _RESOLVED.clear()
        _RESOLVED.update(resolved)
    return dict(resolved)


def snapshot() -> Dict[str, str]:
    with _LOCK:
        if _RESOLVED:
            return dict(_RESOLVED)
    # If not yet refreshed, do a best-effort refresh without DB session.
    return refresh()


def get(key: str, default: Any = None) -> Any:
    k = str(key)
    with _LOCK:
        if k in _RESOLVED:
            return _RESOLVED[k]
    # Fallback: environment
    return os.environ.get(k, default)


def get_str(key: str, default: str = "") -> str:
    v = get(key, default)
    return default if v is None else str(v)


def get_int(key: str, default: int = 0) -> int:
    v = get(key, None)
    try:
        return int(str(v)) if v is not None and str(v).strip() != "" else int(default)
    except Exception:
        return int(default)


def get_float(key: str, default: float = 0.0) -> float:
    v = get(key, None)
    try:
        return float(str(v)) if v is not None and str(v).strip() != "" else float(default)
    except Exception:
        return float(default)


def get_bool(key: str, default: bool = False) -> bool:
    v = get(key, None)
    if v is None:
        return bool(default)
    s = str(v).strip().upper()
    if s in ("1", "YES", "TRUE", "ON", "Y"):
        return True
    if s in ("0", "NO", "FALSE", "OFF", "N"):
        return False
    return bool(default)


def get_bool_env_first(key: str, default: bool = False) -> bool:
    """
    Resolution order (highest priority first):

    1. **Process environment** — `os.environ[key]` when set and non-empty (e.g. from `.env` via
       Docker `env_file` or `environment:`). This wins over Postgres and over the `default` argument.
    2. **Config store** — `get_bool` / `refresh()` snapshot (Postgres `ConfigVar` merged with env
       in `refresh()`, where DB overwrites env for cached keys — but this path is skipped if step 1 applied).
    3. **`default`** — only if the key is absent from both env (step 1) and resolved store (step 2).

    Use for operator flags like `S1_S2_SKIP_THREDDS` where `.env` must override UI/DB config.
    """
    k = str(key)
    raw = os.environ.get(k)
    if raw is not None and str(raw).strip() != "":
        s = str(raw).strip().upper()
        if s in ("1", "YES", "TRUE", "ON", "Y"):
            return True
        if s in ("0", "NO", "FALSE", "OFF", "N"):
            return False
        return bool(default)
    return get_bool(k, default)





