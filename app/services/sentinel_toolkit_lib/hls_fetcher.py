import re
from datetime import datetime
from pathlib import Path

import earthaccess
import pandas as pd
import yaml
from shapely.geometry import Polygon

COLLECTION = ["HLSL30", "HLSS30", "ECO_L2T_STARS"]


def get_data_collection(
    collection: str, startDate: datetime, endDate: datetime, bbox: Polygon, **kwargs
):
    temporal = (
        startDate.strftime("%Y-%m-%dT%H:%M:%S"),
        endDate.strftime("%Y-%m-%dT%H:%M:%S"),
    )
    bounds = bbox.bounds

    assert collection in COLLECTION, "Data is not valid"

    fileList = earthaccess.search_data(
        short_name=collection, bounding_box=bounds, temporal=temporal, cloud_hosted=True
    )
    filter = kwargs.get("filter")

    df = pd.json_normalize(fileList)

    if filter is not None and len(filter) > 0:
        pruned = []
        for granule in fileList:
            for file in granule.data_links():
                for pattern in filter:
                    if re.search(pattern, str(Path(file).name)) is not None:
                        pruned.append(file)
        fileList = pruned
    return df, fileList
