import sys
from pathlib import Path

# sys.path.append("../../sentinel_toolkit")
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from app.services.sentinel_toolkit_lib.build_workflow import write_workflow

workflow = write_workflow(
    "/home/gar305/Documents/geostack/sentinelData/sentinelCodeBase/nci_script/S1A_IW_GRDH_1SDV_20181205T191455_20181205T191520_024894_02BDDF_6522.zip",
    "/home/gar305/Documents/geostack/sentinelData/sentinelCodeBase/nci_script/Processed Products/Subset_S1A_IW_GRDH_1SDV_20181205T191455_20181205T191520_024894_02BDDF_6522_Orb_NR_Cal_TF_TC_Spk_dB_bounds.tif",
    GEO_BOUNDS=[[151.7, -31.5], [151.8, -31.4]],
)

with open("test.xml", "w") as out:
    out.write(workflow)