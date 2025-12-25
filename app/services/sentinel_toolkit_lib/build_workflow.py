from shapely.geometry import box

from .workflow.templates import WORKFLOW_TEMPLATES


def write_workflow(inp_data_file: str, out_data_file: str, **kwargs) -> str:
    """_summary_

    Args:
        inp_data_file (str): _description_
        out_data_file (str): _description_

    Raises:
        ValueError: _description_

    Returns:
        str: _description_
    """

    out = None

    USE_GEO_BOUNDS = False
    USE_PIXEL_BOUNDS = False

    if kwargs.get("GEO_BOUNDS") is not None:
        BOUNDS = kwargs.get("GEO_BOUNDS")
        USE_GEO_BOUNDS = True
        WORKFLOW = WORKFLOW_TEMPLATES["PROCESS_WITH_GEO_BOUNDS"]
    elif kwargs.get("PIXEL_BOUNDS") is not None:
        BOUNDS = kwargs.get("PIXEL_BOUNDS")
        USE_PIXEL_BOUNDS = True
        WORKFLOW = WORKFLOW_TEMPLATES["PROCESS_WITH_PIXEL_BOUNDS"]
    else:
        raise ValueError("Neither geo or pixel bounds are provided")

    if USE_GEO_BOUNDS:
        pass_direction = kwargs.get("direction", "descending")
        bounds = box(*BOUNDS[0], *BOUNDS[1]).wkt
    elif USE_PIXEL_BOUNDS:
        nx = BOUNDS[1][0] - BOUNDS[0][0] + 1
        ny = BOUNDS[1][1] - BOUNDS[0][1] + 1
        bounds = ",".join([BOUNDS[0][0], BOUNDS[0][1], nx, ny])

    if USE_GEO_BOUNDS:
        out = WORKFLOW.format(
            INPUT_FILE=inp_data_file,
            OUTPUT_FILE=out_data_file,
            REGION_GEO_BOUNDS=bounds,
        )
    elif USE_PIXEL_BOUNDS:
        out = WORKFLOW.format(
            INPUT_FILE=inp_data_file,
            OUTPUT_FILE=out_data_file,
            REGION_PIXEL_BOUNDS=bounds,
        )

    return out
