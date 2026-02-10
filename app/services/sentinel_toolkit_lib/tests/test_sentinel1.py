import logging
import os
import shlex
import subprocess as subp
import sys
from datetime import datetime
from pathlib import Path
from tempfile import gettempdir
from time import time
from uuid import uuid4

# sys.path.append("../../sentinel_toolkit")
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from app.services.sentinel_toolkit_lib.build_workflow import write_workflow
from app.services.sentinel_toolkit_lib.config.config import config

global ON_NCI, has_geostack, Band_Name_Maps, Band_Resolution, GPT_EXE
has_geostack = False

GPT_EXE = config["GPT_EXE"]
assert Path(GPT_EXE).is_file(), "GPT installation is not valid"

if "gadi" in os.uname().nodename or "raijin" in os.uname().nodename:
    ON_NCI = True
else:
    ON_NCI = False


def process_with_snap(input_file: str, out_file: str, **kwargs):
    """_summary_

    Args:
        input_file (str): _description_
        out_file (str): _description_

    Raises:
        NotImplementedError: _description_
    """
    WORKFLOW = write_workflow(
        inp_data_file=input_file, out_data_file=out_file, **kwargs
    )
    out_tmp_file = Path(gettempdir()) / (str(uuid4()) + ".xml")
    with open(out_tmp_file, "w") as out:
        out.write(WORKFLOW)

    try:
        if not ON_NCI:
            proc = subp.Popen(
                shlex.split(f"""{GPT_EXE} {out_tmp_file}"""),
                stderr=subp.PIPE,
                stdout=subp.PIPE,
            )
            while proc.poll() is None:
                l = proc.stdout.readline()
                logging.info(l.decode())
        else:
            raise NotImplementedError(
                "SNAP based processing is not supported in NCI yet"
            )
    except:
        os.remove(out_tmp_file)
        return proc.returncode
    finally:
        os.remove(out_tmp_file)

    return proc.returncode


if __name__ == "__main__":
    start = time()
    print(f"Processing started at {datetime.now()}")
    GEO_BOUNDS = [[151.7, -31.5], [151.8, -31.4]]
    inp_data_file = "/home/gar305/Documents/geostack/sentinelData/sentinelCodeBase/nci_script/S1A_IW_GRDH_1SDV_20181205T191455_20181205T191520_024894_02BDDF_6522.zip"
    out_data_file = "/home/gar305/Documents/geostack/sentinelData/sentinelCodeBase/nci_script/Processed Products/Subset_S1A_IW_GRDH_1SDV_20181205T191455_20181205T191520_024894_02BDDF_6522_Orb_NR_Cal_TF_TC_Spk_dB_bounds.tif"
    rc = process_with_snap(inp_data_file, out_data_file, GEO_BOUNDS=GEO_BOUNDS)
    assert rc == 0, "Processing with SNAP GPT failed"
    print(rc)
    end = time()
    print(f"Time taken in processing = {end - start}")