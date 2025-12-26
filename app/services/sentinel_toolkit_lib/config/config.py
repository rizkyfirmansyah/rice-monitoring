import json
from pathlib import Path
from typing import Dict

import yaml

from app.services import config_store

SCRIPT_DIR = Path(__file__).parent

configFile = SCRIPT_DIR / "config.yaml"

with open(configFile, "r") as inp:
    config: Dict[str, str] = yaml.safe_load(inp)

# Allow environment variables to override key settings (useful for Docker)
gpt_exe = config_store.get_str("GPT_EXE", "")
if gpt_exe:
    config["GPT_EXE"] = str(gpt_exe)
