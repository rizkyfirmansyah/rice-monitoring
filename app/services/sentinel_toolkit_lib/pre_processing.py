import logging
import os
import shlex
import shutil
import subprocess as subp
import warnings
from pathlib import Path
from tempfile import gettempdir
from uuid import uuid4

from .build_workflow import write_workflow
from .common import convert_to_COG
from .config.config import config
from .validate_cloud_optimized_geotiff import validate

warnings.filterwarnings("ignore", category=FutureWarning)

os.environ["CPL_ZIP_ENCODING"] = "UTF-8"

global ON_NCI, GPT_EXE

GPT_EXE = config["GPT_EXE"]
assert Path(GPT_EXE).is_file(), "GPT installation is not valid"

if "gadi" in os.uname().nodename or "raijin" in os.uname().nodename:
    ON_NCI = True
else:
    ON_NCI = False


def process_with_snap(input_file: str, out_file: str, **kwargs) -> int:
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
                out = proc.stdout.readline()
                err = proc.stderr.readline()
                logging.info(out.decode())
                logging.error(err.decode())
            assert proc.returncode == 0, "Processing failed"

            if Path(out_file).exists():
                error, _ = validate(out_file)
                if error:
                    convert_to_COG(out_file)
        else:
            raise NotImplementedError(
                "SNAP based processing is not supported in NCI yet"
            )
    except Exception as e:
        outdir = str(Path(out_file).parent)
        xmlFilePath = os.path.basename(out_file).replace(".tif", ".xml")
        if Path(outdir, xmlFilePath).exists():
            os.remove(Path(outdir, xmlFilePath))
        shutil.move(out_tmp_file, Path(outdir, xmlFilePath))
        return 1
    finally:
        if Path(out_tmp_file).exists():
            os.remove(out_tmp_file)
    return 0
