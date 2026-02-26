"""
Troubleshooting test for Sentinel-1/2 download (Thredds, SARA, CDSE).

Diagnoses why S1/S2 folders may be empty:
- Thredds (NCI) unreachable → get_data_collection returns None
- SSH fallback disabled (SSH_SERVER_CONN=False) → no NCI SSH when Thredds down
- SARA (catalogue.copernicus.gov.au) requires .netrc

Run from project root (use project Python/conda env - e.g. conda activate rice-monitoring):
  python app/services/sentinel_toolkit_lib/tests/test_download_sentinel.py

  # Or via pytest:
  python -m pytest app/services/sentinel_toolkit_lib/tests/test_download_sentinel.py -v -s

Env overrides:
  SENTINEL_TEST_BBOX: JSON [[minx,miny],[maxx,maxy]] - default Tabanan (Bali)
  SENTINEL_TEST_YEAR: default 2025
  SENTINEL_TEST_MONTHS: comma list e.g. 1,2,3,4 for Jan-Apr
"""
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Ensure project root is on path (parents[4] = project root for .../app/services/.../tests/file.py)
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

# Tabanan (Bali) bbox - [[minx,miny],[maxx,maxy]] in WGS84
TABANAN_BBOX = [[114.95, -8.55], [115.25, -8.25]]
THREDDS_BASE = "https://thredds.nci.org.au/thredds/catalog/"
SARA_SERVICE = "https://catalogue.copernicus.gov.au/odata/v1"


def _get_bbox() -> List[Tuple[float, float]]:
    raw = os.environ.get("SENTINEL_TEST_BBOX", "")
    if raw:
        try:
            arr = json.loads(raw)
            return [(float(arr[0][0]), float(arr[0][1])), (float(arr[1][0]), float(arr[1][1]))]
        except (json.JSONDecodeError, (IndexError, KeyError, TypeError)):
            pass
    return [(TABANAN_BBOX[0][0], TABANAN_BBOX[0][1]), (TABANAN_BBOX[1][0], TABANAN_BBOX[1][1])]


def _get_year() -> int:
    return int(os.environ.get("SENTINEL_TEST_YEAR", "2025"))


def _get_months() -> List[int]:
    raw = os.environ.get("SENTINEL_TEST_MONTHS", "1,2,3,4")
    return [int(m.strip()) for m in raw.split(",") if m.strip()]


def check_thredds_reachable() -> Tuple[bool, str]:
    """Check if Thredds NCI server is reachable."""
    try:
        import requests

        rc = requests.get(THREDDS_BASE, allow_redirects=True, timeout=15)
        ok = int(rc.status_code) < 400
        return ok, f"HTTP {rc.status_code}" if ok else f"HTTP {rc.status_code}"
    except Exception as e:
        return False, str(e)


def run_diagnostics(
    collection: str = "s1",
    bbox: Optional[List[Tuple[float, float]]] = None,
    year: Optional[int] = None,
    months: Optional[List[int]] = None,
) -> Dict[str, Any]:
    """Run Sentinel download diagnostics and print results."""
    bbox = bbox or _get_bbox()
    year = year or _get_year()
    months = months or _get_months()

    from app.services import config_store
    from app.services.sentinel_toolkit_lib.common import get_server_status
    from app.services.sentinel_toolkit_lib.config.config import config

    prefix = config["DATA_SOURCE"]["remote"]
    default_ssh = config.get("DATA_SOURCE", {}).get("ssh_server_conn", False)
    ssh_conn = config_store.get_bool("SSH_SERVER_CONN", default_ssh)

    print("=" * 60)
    print(f"Sentinel-{collection.upper()} Download Diagnostics")
    print("=" * 60)
    print(f"AOI bbox: {bbox}")
    print(f"Year: {year}, Months: {months}")
    print(f"SSH_SERVER_CONN: {ssh_conn}")
    print()

    result: Dict[str, Any] = {
        "thredds_reachable": False,
        "get_data_collection": {},
        "get_sara_collection": {},
    }

    # 1. Thredds reachability
    print("[1] Thredds (NCI) reachability")
    ok, msg = check_thredds_reachable()
    result["thredds_reachable"] = ok
    print(f"     {prefix}")
    print(f"     {'OK' if ok else 'FAIL'}: {msg}")
    print()

    # 2. get_data_collection (Thredds / SSH)
    print("[2] get_data_collection (Thredds catalog)")
    from app.services.sentinel_toolkit_lib.build_catalog import get_data_collection

    for mm in months:
        try:
            rc = get_data_collection(
                collection=collection.lower(),
                yyyy=year,
                mm=mm,
                bbox=bbox,
                search_method="dist",
            )
            if rc is None:
                result["get_data_collection"][mm] = {"count": 0, "reason": "None (Thredds down / SSH disabled)"}
                print(f"     {year}-{mm:02d}: None (Thredds unreachable or SSH disabled)")
            elif hasattr(rc, "__len__") and len(rc) > 0:
                n = len(rc)
                files = list(rc["filename"])[:3] if hasattr(rc, "columns") and "filename" in rc.columns else []
                result["get_data_collection"][mm] = {"count": n, "files": files}
                print(f"     {year}-{mm:02d}: OK {n} products")
            else:
                result["get_data_collection"][mm] = {"count": 0, "reason": "empty"}
                print(f"     {year}-{mm:02d}: 0 products (empty catalog for AOI)")
        except Exception as e:
            result["get_data_collection"][mm] = {"error": str(e)}
            print(f"     {year}-{mm:02d}: ERROR {e}")
    print()

    # 3. get_SARA_collection (Copernicus AU - requires .netrc)
    print("[3] get_SARA_collection (catalogue.copernicus.gov.au)")
    try:
        from netrc import netrc

        try:
            n = netrc()
        except FileNotFoundError:
            n = None
        hosts = getattr(n, "hosts", {}) or {} if n else {}
        has_creds = "catalogue.copernicus.gov.au" in hosts
        if not has_creds:
            result["get_sara_collection"] = {"reason": ".netrc missing catalogue.copernicus.gov.au"}
            print("     SKIP: Add catalogue.copernicus.gov.au to ~/.netrc")
        else:
            from app.services.sentinel_toolkit_lib.build_catalog import get_SARA_collection

            for mm in months:
                try:
                    rc = get_SARA_collection(
                        collection=collection.lower(),
                        yyyy=year,
                        mm=mm,
                        bbox=bbox,
                        search_method="dist",
                        outdir=tempfile.gettempdir(),
                        fetch=False,
                    )
                    if rc is not None and hasattr(rc, "__len__") and len(rc) > 0:
                        n = len(rc)
                        result["get_sara_collection"][mm] = {"count": n}
                        print(f"     {year}-{mm:02d}: OK {n} products")
                    else:
                        result["get_sara_collection"][mm] = {"count": 0}
                        print(f"     {year}-{mm:02d}: 0 products")
                except Exception as e:
                    result["get_sara_collection"][mm] = {"error": str(e)}
                    print(f"     {year}-{mm:02d}: ERROR {e}")
    except Exception as e:
        result["get_sara_collection"] = {"error": str(e)}
        print(f"     ERROR: {e}")
    print()

    # 4. Recommendations
    print("=" * 60)
    print("RECOMMENDATIONS")
    print("=" * 60)
    if not result["thredds_reachable"]:
        print("- Thredds (NCI) is unreachable from this network.")
        print("  Option A: Set SSH_SERVER_CONN=True to use NCI SSH fallback (requires SSH access).")
        print("  Option B: Use get_SARA_collection - add catalogue.copernicus.gov.au to ~/.netrc")
        print("  Option C: Add CDSE fallback path when Thredds returns None (future enhancement)")
    def _has_products(d: dict) -> bool:
        for v in d.values():
            if isinstance(v, dict) and v.get("count", 0) > 0:
                return True
        return False

    any_data = _has_products(result["get_data_collection"])
    any_sara = _has_products(result["get_sara_collection"]) if isinstance(result["get_sara_collection"], dict) else False
    if not any_data and not any_sara:
        print("- No products found from Thredds or SARA. Check:")
        print("  - AOI bbox overlaps Sentinel coverage")
        print("  - Year/month have published products")
        print("  - For S1: IW_GRDH_1S product type at Copernicus AU")
    else:
        print("- At least one catalog returned products. If folder still empty:")
        print("  - Check download URLs (HTTPServer) are reachable")
        print("  - CDSE fallback requires CDSE_USERNAME + CDSE_PASSWORD for failed downloads")
    print("=" * 60)
    return result


def test_thredds_reachable():
    """Pytest: Thredds NCI is reachable."""
    ok, msg = check_thredds_reachable()
    if not ok:
        import pytest

        pytest.skip(f"Thredds unreachable: {msg}")
    assert ok, msg


def test_get_data_collection_s1():
    """Pytest: get_data_collection returns S1 products for Tabanan 2025 Jan-Apr."""
    from app.services.sentinel_toolkit_lib.build_catalog import get_data_collection

    bbox = _get_bbox()
    rc = get_data_collection(collection="s1", yyyy=_get_year(), mm=1, bbox=bbox, search_method="dist")
    if rc is None:
        import pytest

        pytest.skip("Thredds unreachable or SSH disabled - get_data_collection returned None")
    assert rc is not None
    # Empty is acceptable (no S1 overlap for AOI/date)
    assert hasattr(rc, "__len__")


def test_sentinel_download_diagnostics():
    """Pytest: run full diagnostics (no hard asserts)."""
    result = run_diagnostics(collection="s1")
    assert "thredds_reachable" in result
    assert "get_data_collection" in result


if __name__ == "__main__":
    result = run_diagnostics(collection="s1")
    sys.exit(0)
