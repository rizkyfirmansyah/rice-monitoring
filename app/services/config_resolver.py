"""Runtime config variable resolution.

We store many config vars as templates (e.g. "$BALI_BASE_DIR/results/id_slices_<AOI_SLUG>").
This module expands:
- <AOI_SLUG> and <AOI> placeholders
- $VARS / ${VARS} references using the current mapping

It is intentionally conservative and bounded (few passes) to avoid infinite loops.
"""

from __future__ import annotations

import re
from typing import Dict


_DOLLAR_VAR = re.compile(r"\$(\w+)|\$\{([^}]+)\}")


def _expand_dollar_vars(value: str, mapping: Dict[str, str]) -> str:
    def repl(m: re.Match) -> str:
        k = m.group(1) or m.group(2) or ""
        return str(mapping.get(k, m.group(0)))

    return _DOLLAR_VAR.sub(repl, value)


def resolve_templates(raw: Dict[str, str], max_passes: int = 6) -> Dict[str, str]:
    """
    Resolve template variables to concrete values.

    - Uses AOI_SLUG if present to replace <AOI_SLUG> / <AOI>
    - Expands $VARS/${VARS} by looking up in the (progressively resolved) mapping
    """
    resolved = {k: ("" if v is None else str(v)) for k, v in (raw or {}).items()}

    # Pass loop: expand placeholders + $VARS until stable (or limit reached)
    for _ in range(max_passes):
        changed = False
        aoi_slug = resolved.get("AOI_SLUG", "")
        for k, v in list(resolved.items()):
            if not isinstance(v, str):
                v = str(v)

            new_v = v
            if aoi_slug:
                new_v = new_v.replace("<AOI_SLUG>", aoi_slug).replace("<AOI>", aoi_slug)

            new_v = _expand_dollar_vars(new_v, resolved)

            if new_v != v:
                resolved[k] = new_v
                changed = True

        if not changed:
            break

    return resolved






