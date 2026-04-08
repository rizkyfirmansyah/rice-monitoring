#!/usr/bin/env python3
"""Render deploy/geoserver/web.xml from web.xml.template using DOMAIN_NAME from .env."""

from pathlib import Path
import os
import re
import sys


ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / ".env"
TPL_PATH = ROOT / "deploy" / "geoserver" / "web.xml.template"
OUT_PATH = ROOT / "deploy" / "geoserver" / "web.xml"


def _read_env_file(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.exists():
        return env
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def main() -> int:
    if not TPL_PATH.exists():
        print(f"Template not found: {TPL_PATH}", file=sys.stderr)
        return 1

    env = _read_env_file(ENV_PATH)
    domain = os.environ.get("DOMAIN_NAME") or env.get("DOMAIN_NAME")
    if not domain:
        print(
            "DOMAIN_NAME is not set. Define it in .env or export DOMAIN_NAME before rendering.",
            file=sys.stderr,
        )
        return 1

    text = TPL_PATH.read_text(encoding="utf-8")
    text = re.sub(r"\$\{?DOMAIN_NAME\}?", domain, text)

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(text, encoding="utf-8")
    print(f"Rendered {OUT_PATH} with DOMAIN_NAME={domain}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
