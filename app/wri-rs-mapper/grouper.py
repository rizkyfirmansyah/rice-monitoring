import os
import shutil
from pathlib import Path
from typing import List, Dict

filelist = Path(Path.cwd()).glob("*.tif")
fileDates: Dict[str, List[Path]] = {}

for file in filelist:
    fdate = str(file).split('.')[3].split('T')[0]
    if fdate not in fileDates:
        fileDates[fdate] = [file]
    else:
        fileDates[fdate].append(file)

for fdate in fileDates:
    Path(Path.cwd(), fdate).mkdir(exist_ok=True)
    for file in fileDates[fdate]:
        if not Path(Path.cwd(), fdate, str(file.name)).exists():
            shutil.copyfile(file, Path(Path.cwd(), fdate, str(file.name)))
        if Path(Path.cwd(), fdate, str(file.name)).exists():
            os.remove(file)