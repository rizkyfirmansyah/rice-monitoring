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


def _validate_snap_geotiff_output(out_file: str) -> bool:
    """
    SNAP can exit 0 while leaving a truncated GeoTIFF (TIFFFillTile read errors).
    Force a full GDAL decode before accepting the product.
    """
    from app.services.rs_mapper_lib.s1_validate import gdal_can_decode_entire_geotiff

    path = Path(out_file)
    if not path.exists() or path.stat().st_size <= 0:
        logging.error("SNAP output missing or empty: %s", out_file)
        return False
    ok, err = gdal_can_decode_entire_geotiff(path)
    if ok:
        return True
    logging.error(
        "SNAP output failed full GDAL decode (truncated/corrupt GeoTIFF): %s — %s",
        out_file,
        err,
    )
    try:
        path.unlink(missing_ok=True)
    except Exception:
        pass
    sidecar = path.with_suffix(".xml")
    try:
        sidecar.unlink(missing_ok=True)
    except Exception:
        pass
    return False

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
        if proc.returncode != 0:
            logging.error("SNAP GPT failed rc=%s for %s", proc.returncode, input_file)
            try:
                Path(out_file).unlink(missing_ok=True)
            except Exception:
                pass
            return 1

        if not _validate_snap_geotiff_output(out_file):
            return 1

        if Path(out_file).exists():
            # Optional COG normalization for SNAP outputs.
            # Default is OFF here; Step-2 (rs_preprocessing) now owns S1 normalization.
            force_cog = str(
                kwargs.get(
                    "force_cog_normalize",
                    config.get("S1_FORCE_COG_NORMALIZE", "false"),
                )
            ).strip().lower() in ("1", "true", "yes", "on")

            error, _ = validate(out_file)
            if error:
                logging.warning(
                    "SNAP output failed COG validation; converting to normalized COG: %s",
                    out_file,
                )
                if not convert_to_COG(out_file):
                    logging.error("COG conversion failed for %s", out_file)
            elif force_cog:
                logging.info(
                    "Normalizing SNAP GeoTIFF to COG for downstream compatibility: %s",
                    out_file,
                )
                if not convert_to_COG(out_file):
                    logging.warning(
                        "COG normalization failed for %s; keeping original SNAP output.",
                        out_file,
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
