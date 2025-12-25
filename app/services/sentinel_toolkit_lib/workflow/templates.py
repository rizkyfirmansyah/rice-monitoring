from pathlib import Path

SCRIPT_DIR = Path(__file__).parent

WORKFLOW_TEMPLATES = {
    "PROCESS_WITH_GEO_BOUNDS": open(
        SCRIPT_DIR / "processing_geo_bounds.xml.template", "r"
    ).read(),
    "PROCESS_WITH_PIXEL_BOUNDS": open(
        SCRIPT_DIR / "processing_pixel_bounds.xml.template", "r"
    ).read(),
}
