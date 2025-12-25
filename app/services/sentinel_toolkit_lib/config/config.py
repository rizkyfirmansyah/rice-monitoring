import json
from pathlib import Path
from typing import Dict

import yaml

import os

SCRIPT_DIR = Path(__file__).parent

configFile = SCRIPT_DIR / "config.yaml"

with open(configFile, "r") as inp:
    config: Dict[str, str] = yaml.safe_load(inp)

# Allow environment variables to override key settings (useful for Docker)
if os.environ.get("GPT_EXE"):
    config["GPT_EXE"] = os.environ["GPT_EXE"]
