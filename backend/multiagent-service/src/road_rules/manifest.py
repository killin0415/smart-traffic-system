"""Identify the actual compiler and region, including a custom source selector.

The data-init recipe additionally covers SQL, loaders and the VD seeder. The
routing image only ships these Python modules, so verify them independently
at startup too. Do not put a potentially credential-bearing URL in a dump.
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

DEFAULT_BBOX = "121.45,24.96,121.67,25.21"


def publication(recipe: str, source_hash: str) -> dict[str, str]:
    if not all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in (recipe, source_hash)):
        raise ValueError("missing or invalid graph fingerprints; run data-init")
    compiler = hashlib.sha256()
    for path in sorted(Path(__file__).parent.glob("*.py")):
        compiler.update(path.name.encode() + b"\n")
        compiler.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return {
        "compiler": compiler.hexdigest(),
        "bbox": os.environ.get("BBOX") or DEFAULT_BBOX,
        "source_key": hashlib.sha256(os.environ.get("PBF_URL", "").encode()).hexdigest(),
        "recipe": recipe,
        "source_hash": source_hash,
    }
