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


def process_with_snap(input_file: str, out_file: str, **kwargs) -> int:
    """_summary_

    Args:
        input_file (str): _description_
        out_file (str): _description_

    Raises:
        NotImplementedError: _description_
    """

    gpt_exe = str(config.get("GPT_EXE", "")).strip()
    if not gpt_exe or not Path(gpt_exe).is_file():
        logging.error("GPT installation is not valid; set GPT_EXE to a valid SNAP gpt binary path.")
        return 1

    WORKFLOW = write_workflow(
        inp_data_file=input_file, out_data_file=out_file, **kwargs
    )
    out_tmp_file = Path(gettempdir()) / (str(uuid4()) + ".xml")
    with open(out_tmp_file, "w") as out:
        out.write(WORKFLOW)

    try:
        proc = subp.Popen(
            shlex.split(f"""{gpt_exe} {out_tmp_file}"""),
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
