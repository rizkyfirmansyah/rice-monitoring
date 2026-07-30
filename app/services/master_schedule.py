"""Master pipeline sync checkpoint + schedule helpers.

Persists last successful run scope so cron can advance the year/month window
and reschedule to last_success + interval_days at the configured wall-clock time.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

SYNC_CHECKPOINT_KEY = "MASTER_PIPELINE_SYNC_CHECKPOINT"
CRON_ARMED_KEY = "MASTER_PIPELINE_CRON_ARMED"


def advance_year_month_window(
    years: Optional[List[int]],
    months: Optional[List[int]],
) -> Tuple[List[int], List[int]]:
    """
    Advance past the latest covered calendar month by one month.

    Example: years=[2026], months=[5,6] → years=[2026], months=[7]
    December rolls to January of the next year.
    """
    ys = [int(y) for y in (years or []) if y is not None]
    ms = [int(m) for m in (months or []) if m is not None and 1 <= int(m) <= 12]

    if not ys and not ms:
        today = date.today()
        return [today.year], [today.month]

    if not ys:
        ys = [date.today().year]
    if not ms:
        ms = [date.today().month]

    max_year = max(ys)
    # Months belonging to the max year only (if multi-year spans, prefer max year months)
    months_in_max_year = [m for m in ms if m]
    # If years span multiple, treat months as applying to max_year (master pipeline convention)
    last_month = max(months_in_max_year) if months_in_max_year else 12
    last = date(max_year, last_month, 1)

    if last.month == 12:
        nxt = date(last.year + 1, 1, 1)
    else:
        nxt = date(last.year, last.month + 1, 1)

    return [nxt.year], [nxt.month]


def compute_next_run_after_success(
    *,
    last_successful_sync_at: datetime,
    interval_days: int,
    hour: int,
    minute: int,
    tz_name: str = "UTC",
    now: Optional[datetime] = None,
) -> datetime:
    """
    Next run = (last_success date in cron TZ) + interval_days at HH:MM.
    If that datetime is already past now, bump forward by interval_days until future.
    Returns timezone-aware datetime.
    """
    days = max(1, int(interval_days))
    try:
        from zoneinfo import ZoneInfo

        tz = ZoneInfo(tz_name or "UTC")
    except Exception:
        tz = None

    if last_successful_sync_at.tzinfo is None:
        # Treat naive UTC timestamps as UTC
        try:
            from zoneinfo import ZoneInfo

            last_aware = last_successful_sync_at.replace(tzinfo=ZoneInfo("UTC"))
        except Exception:
            last_aware = last_successful_sync_at
    else:
        last_aware = last_successful_sync_at

    if tz is not None:
        last_local = last_aware.astimezone(tz)
        now_local = (now.astimezone(tz) if now and now.tzinfo else datetime.now(tz))
    else:
        last_local = last_aware.replace(tzinfo=None) if last_aware.tzinfo else last_aware
        now_local = now.replace(tzinfo=None) if (now and now.tzinfo) else (now or datetime.now())

    candidate_date = last_local.date() + timedelta(days=days)
    candidate = datetime(
        candidate_date.year,
        candidate_date.month,
        candidate_date.day,
        int(hour),
        int(minute),
        0,
        0,
        tzinfo=tz,
    ) if tz is not None else datetime(
        candidate_date.year,
        candidate_date.month,
        candidate_date.day,
        int(hour),
        int(minute),
        0,
        0,
    )

    while candidate <= now_local:
        candidate = candidate + timedelta(days=days)

    return candidate


def build_sync_scope_from_request(req: Any) -> Dict[str, Any]:
    """Extract durable sync scope fields from a MasterPipelineRequest-like object."""
    aoi = getattr(req, "aoi", None)
    if isinstance(aoi, str):
        aoi_list = [aoi] if aoi.strip() else []
    elif isinstance(aoi, list):
        aoi_list = [str(x).strip() for x in aoi if str(x).strip()]
    else:
        aoi_list = []

    years = getattr(req, "years", None)
    months = getattr(req, "months", None)
    collection = getattr(req, "collection", None)
    if isinstance(collection, str):
        collection_list = [c.strip() for c in collection.split(",") if c.strip()]
    elif isinstance(collection, list):
        collection_list = [str(c).strip() for c in collection if str(c).strip()]
    else:
        collection_list = ["s1", "HLSS30", "HLSL30"]

    years_list: List[int] = []
    if isinstance(years, list):
        for y in years:
            try:
                years_list.append(int(y))
            except Exception:
                continue
    elif years is not None:
        try:
            years_list.append(int(years))
        except Exception:
            pass

    months_list: List[int] = []
    if isinstance(months, list):
        for m in months:
            try:
                mi = int(m)
                if 1 <= mi <= 12:
                    months_list.append(mi)
            except Exception:
                continue

    return {
        "aoi": aoi_list,
        "years": years_list,
        "months": months_list,
        "collection": collection_list,
        "hls_preprocessing_enabled": bool(getattr(req, "hls_preprocessing_enabled", True)),
        "s2_l2a_ndvi_enabled": bool(getattr(req, "s2_l2a_ndvi_enabled", False)),
        "include_training": bool(getattr(req, "include_training", False)),
        "phenology_processing_enabled": bool(getattr(req, "phenology_processing_enabled", False)),
        "phenology_step3_rice_extent_tif": getattr(req, "phenology_step3_rice_extent_tif", None),
        "phenology_composite_days": int(getattr(req, "phenology_composite_days", 30) or 30),
        "phenology_composite_agg": str(getattr(req, "phenology_composite_agg", "median") or "median"),
        "phenology_thresholds": dict(getattr(req, "phenology_thresholds", None) or {}),
        "frequency": int(getattr(req, "frequency", 30) or 30),
        "sensor": str(getattr(req, "sensor", "sentinel30") or "sentinel30"),
        "index": getattr(req, "index", "NDVI"),
        "sentinel_option": str(getattr(req, "sentinel_option", "fetch") or "fetch"),
    }


def build_checkpoint(
    *,
    sync_scope: Dict[str, Any],
    pipeline_id: Optional[int],
    source: str,
    last_successful_sync_at: Optional[datetime] = None,
) -> Dict[str, Any]:
    ts = last_successful_sync_at or datetime.utcnow()
    if ts.tzinfo is None:
        iso = ts.isoformat() + "Z"
    else:
        iso = ts.isoformat()
    payload = dict(sync_scope or {})
    payload.update(
        {
            "last_successful_sync_at": iso,
            "pipeline_id": int(pipeline_id) if pipeline_id is not None else None,
            "source": str(source or "manual"),
        }
    )
    return payload


def _upsert_config_var(db: Any, key: str, value: Optional[str]) -> None:
    from app.database import ConfigVar

    row = db.query(ConfigVar).filter(ConfigVar.key == key).first()
    if value is None:
        if row is not None:
            db.delete(row)
        return
    if row is None:
        db.add(ConfigVar(key=key, value=value))
    else:
        row.value = value


def save_sync_checkpoint(db: Any, checkpoint: Dict[str, Any]) -> Dict[str, Any]:
    payload = json.dumps(checkpoint, default=str)
    _upsert_config_var(db, SYNC_CHECKPOINT_KEY, payload)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    try:
        import os

        os.environ[SYNC_CHECKPOINT_KEY] = payload
    except Exception:
        pass
    return checkpoint


def load_sync_checkpoint(db: Optional[Any] = None) -> Optional[Dict[str, Any]]:
    raw = None
    if db is not None:
        try:
            from app.database import ConfigVar

            row = db.query(ConfigVar).filter(ConfigVar.key == SYNC_CHECKPOINT_KEY).first()
            if row is not None and row.value:
                raw = str(row.value)
        except Exception as e:
            logger.warning("Failed to load sync checkpoint from DB: %s", e)

    if not raw:
        try:
            import os

            raw = os.environ.get(SYNC_CHECKPOINT_KEY) or ""
        except Exception:
            raw = ""

    if not raw or not str(raw).strip():
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def set_cron_armed(db: Any, armed: bool) -> None:
    value = "true" if armed else "false"
    _upsert_config_var(db, CRON_ARMED_KEY, value)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    try:
        import os

        os.environ[CRON_ARMED_KEY] = value
    except Exception:
        pass


def is_cron_armed(db: Optional[Any] = None) -> bool:
    raw = None
    if db is not None:
        try:
            from app.database import ConfigVar

            row = db.query(ConfigVar).filter(ConfigVar.key == CRON_ARMED_KEY).first()
            if row is not None and row.value is not None:
                raw = str(row.value).strip().lower()
        except Exception:
            raw = None
    if raw is None:
        try:
            import os

            raw = str(os.environ.get(CRON_ARMED_KEY, "")).strip().lower()
        except Exception:
            raw = ""
    if not raw:
        return False
    return raw in ("1", "true", "yes", "on")


def request_kwargs_from_checkpoint(
    checkpoint: Dict[str, Any],
    *,
    advance_window: bool = True,
) -> Dict[str, Any]:
    """Build MasterPipelineRequest kwargs from a checkpoint (optionally advancing months)."""
    years = checkpoint.get("years") or []
    months = checkpoint.get("months") or []
    if advance_window:
        years, months = advance_year_month_window(years, months)

    kwargs: Dict[str, Any] = {
        "aoi": list(checkpoint.get("aoi") or []) or None,
        "years": list(years) if years else None,
        "months": list(months) if months else None,
        "collection": list(checkpoint.get("collection") or ["s1", "HLSS30", "HLSL30"]),
        "hls_preprocessing_enabled": bool(checkpoint.get("hls_preprocessing_enabled", True)),
        "s2_l2a_ndvi_enabled": bool(checkpoint.get("s2_l2a_ndvi_enabled", False)),
        "include_training": bool(checkpoint.get("include_training", False)),
        "phenology_processing_enabled": bool(checkpoint.get("phenology_processing_enabled", False)),
        "phenology_composite_days": int(checkpoint.get("phenology_composite_days") or 30),
        "phenology_composite_agg": str(checkpoint.get("phenology_composite_agg") or "median"),
        "frequency": int(checkpoint.get("frequency") or 30),
        "sensor": str(checkpoint.get("sensor") or "sentinel30"),
        "sentinel_option": str(checkpoint.get("sentinel_option") or "fetch"),
        "cleanup_raw": False,
        "cleanup_after_publish": False,
    }
    idx = checkpoint.get("index")
    if idx is not None:
        kwargs["index"] = idx
    thr = checkpoint.get("phenology_thresholds")
    if isinstance(thr, dict) and thr:
        kwargs["phenology_thresholds"] = thr
    extent = checkpoint.get("phenology_step3_rice_extent_tif")
    if extent:
        kwargs["phenology_step3_rice_extent_tif"] = extent
    return kwargs
