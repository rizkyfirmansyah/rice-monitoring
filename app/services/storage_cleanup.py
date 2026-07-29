"""
Purge pipeline intermediate artifacts (Steps 1–4) while preserving GeoServer WMS.

Canonical data roots under BALI_BASE_DIR:
  boundaries/, intermediary/, results/, reference/, logs/

Cleanup deletes ONLY:
  - intermediary/   (downloads, mosaics, indices, S1/S2 stacks)
  - results/        (local inference/phenology rasters + run shards)

Never touches boundaries/, reference/ (incl. training samples), or logs/.
Published WMS layers live in GeoServer + PostGIS and are never modified here.
"""
from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger(__name__)

# Only these top-level dirs are reclaimable by auto/manual cleanup.
CLEANUP_TOP_LEVEL_DIRS: Set[str] = {
    "intermediary",
    "results",
}

# Explicit preserve list (everything else under base is also left alone).
PRESERVE_TOP_LEVEL_DIRS: Set[str] = {
    "boundaries",
    "reference",
    "logs",
}


def _resolve_data_base() -> Path:
    raw = (
        os.environ.get("DATA_BASE_DIR")
        or os.environ.get("BALI_BASE_DIR")
        or "/app/data"
    )
    p = Path(str(raw)).expanduser()
    if not p.is_absolute():
        p = (Path(__file__).resolve().parents[2] / p).resolve()
    else:
        p = p.resolve()
    project_data = (Path(__file__).resolve().parents[2] / "data").resolve()
    if not p.exists() and project_data.exists():
        return project_data
    return p


def _resolve_optional_dir(env_keys: List[str], fallback: Optional[Path] = None) -> Optional[Path]:
    for key in env_keys:
        raw = os.environ.get(key)
        if raw and str(raw).strip():
            p = Path(str(raw).strip()).expanduser()
            try:
                return p.resolve()
            except Exception:
                return p
    return fallback


def _safe_rmtree(path: Path, *, allowed_roots: List[Path], deleted: List[str], skipped: List[str]) -> None:
    try:
        rp = path.resolve()
    except Exception:
        rp = path

    if not rp.exists():
        return

    allowed = False
    for root in allowed_roots:
        try:
            rp.relative_to(root.resolve())
            allowed = True
            break
        except Exception:
            continue
    if not allowed:
        skipped.append(str(rp))
        logger.warning("Skipping cleanup path outside allowed roots: %s", rp)
        return

    try:
        if rp.is_file() or rp.is_symlink():
            rp.unlink(missing_ok=True)
        else:
            shutil.rmtree(rp, ignore_errors=True)
        deleted.append(str(rp))
    except OSError as e:
        skipped.append(f"{rp}: {e}")
        logger.warning("Failed to delete %s: %s", rp, e)


def cleanup_pipeline_intermediates(
    *,
    db_session: Any = None,
    clear_db_records: bool = True,
) -> Dict[str, Any]:
    """
    Delete only ``intermediary/`` and ``results/`` under the shared volume.

    Preserves:
    - GeoServer workspace / WMS layers (never called)
    - PostGIS feature tables used by published layers (never touched)
    - boundaries/, reference/ (incl. training/), logs/
    """
    base = _resolve_data_base()
    deleted: List[str] = []
    skipped: List[str] = []
    missing: List[str] = []

    geoserver_data = _resolve_optional_dir(["GEOSERVER_DATA_ROOT"])
    allowed_roots: List[Path] = [base]
    protected: List[Path] = []
    if geoserver_data is not None:
        protected.append(geoserver_data)

    if base.exists():
        for name in sorted(CLEANUP_TOP_LEVEL_DIRS):
            child = base / name
            if not child.exists():
                missing.append(str(child))
                continue

            skip_protected = False
            for prot in protected:
                try:
                    prot.resolve().relative_to(child.resolve())
                    skip_protected = True
                    break
                except Exception:
                    pass
                try:
                    child.resolve().relative_to(prot.resolve())
                    skip_protected = True
                    break
                except Exception:
                    pass
            if skip_protected:
                skipped.append(f"{child} (geoserver data root)")
                continue

            _safe_rmtree(child, allowed_roots=allowed_roots, deleted=deleted, skipped=skipped)

        # Record preserved roots for observability.
        for name in sorted(PRESERVE_TOP_LEVEL_DIRS):
            p = base / name
            if p.exists():
                skipped.append(str(p))
    else:
        missing.append(str(base))

    db_cleared = {"imagery_files": 0, "pipeline_artifacts": 0}
    if clear_db_records and db_session is not None:
        try:
            from app.database import ImageryFile, PipelineArtifact

            n_img = db_session.query(ImageryFile).delete(synchronize_session=False)
            n_art = db_session.query(PipelineArtifact).delete(synchronize_session=False)
            db_session.commit()
            db_cleared = {
                "imagery_files": int(n_img or 0),
                "pipeline_artifacts": int(n_art or 0),
            }
        except Exception as e:
            try:
                db_session.rollback()
            except Exception:
                pass
            logger.warning("Failed to clear imagery/artifact DB rows: %s", e)
            skipped.append(f"db_clear: {e}")

    summary = {
        "ok": True,
        "base_dir": str(base),
        "deleted": deleted,
        "deleted_count": len(deleted),
        "skipped": skipped,
        "missing": missing,
        "db_cleared": db_cleared,
        "cleanup_targets": sorted(CLEANUP_TOP_LEVEL_DIRS),
        "preserved": sorted(PRESERVE_TOP_LEVEL_DIRS),
        "message": (
            f"Removed {len(deleted)} path(s) under intermediary/ and results/. "
            "boundaries/, reference/ (incl. training/), logs/, and GeoServer WMS were not modified."
        ),
    }
    logger.info(
        "Intermediate cleanup: deleted=%s targets=%s db=%s",
        len(deleted),
        sorted(CLEANUP_TOP_LEVEL_DIRS),
        db_cleared,
    )
    return summary
