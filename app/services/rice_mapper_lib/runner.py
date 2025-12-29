from __future__ import annotations

import os
import runpy
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class ScriptRunResult:
    script: str
    argv: List[str]
    ok: bool
    error: Optional[str] = None


class EnvScope:
    """
    Temporarily apply environment variables; restore previous values on exit.
    """

    def __init__(self, updates: Dict[str, str]):
        self._updates = {k: str(v) for k, v in (updates or {}).items()}
        self._prev: Dict[str, Optional[str]] = {}

    def __enter__(self):
        for k, v in self._updates.items():
            self._prev[k] = os.environ.get(k)
            os.environ[k] = v
        return self

    def __exit__(self, exc_type, exc, tb):
        for k, prev in self._prev.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev


class PythonScriptRunner:
    """
    In-process script runner (no subprocess).

    Note: this does not require `os.chdir()`; scripts should rely on absolute paths (BALI_BASE_DIR, etc.).
    """

    def __init__(self, *, logger: Optional[Any] = None):
        self.logger = logger

    def run(self, *, script_path: Path, argv: List[str], extra_env: Optional[Dict[str, str]] = None) -> ScriptRunResult:
        original_argv = sys.argv[:]
        try:
            if self.logger:
                try:
                    self.logger.info(f"[rice_mapper_lib] runpy: {script_path} argv={argv}")
                except Exception:
                    pass

            with EnvScope(extra_env or {}):
                sys.argv = list(argv)
                runpy.run_path(str(script_path), run_name="__main__")
            return ScriptRunResult(script=str(script_path), argv=list(argv), ok=True)
        except SystemExit as e:
            # Many scripts call SystemExit on error; treat non-zero as failure.
            code = getattr(e, "code", None)
            ok = (code == 0) or (code is None)
            return ScriptRunResult(script=str(script_path), argv=list(argv), ok=ok, error=str(e))
        except Exception as e:
            return ScriptRunResult(script=str(script_path), argv=list(argv), ok=False, error=str(e))
        finally:
            sys.argv = original_argv






