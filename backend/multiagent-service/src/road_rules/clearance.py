"""Model envelope for ordinary-car routing, not measured vehicle dimensions."""
from __future__ import annotations

import re

# Product assumptions, in metres and metric tonnes, not statutory defaults.
_REQUIRED = {
    "width": 1.8, "maxwidth": 1.8, "maxwidth:physical": 1.8,
    "maxheight": 1.6, "maxheight:physical": 1.6, "maxlength": 4.5,
    "maxweight": 1.8, "maxweightrating": 2.0,
}
_NUMBER = re.compile(r"(\d+(?:\.\d+)?)\s*([a-z]*)")
_FEET = re.compile(r"""(\d+)'(?:(\d+)")?""")


def _limit(value: str, weight: bool) -> float:
    value = value.strip().lower()
    if value in {"none", "default"}:
        return float("inf")
    measured = _NUMBER.fullmatch(value)
    if measured:
        units = {"": 1, "t": 1, "kg": .001} if weight else {"": 1, "m": 1, "cm": .01}
        return float(measured[1]) * units.get(measured[2], 0)
    if not weight and (feet := _FEET.fullmatch(value)):
        return (int(feet[1]) * 12 + int(feet[2] or 0)) * .0254
    return 0  # e.g. below_default without a known clearance


def fits_car(tags: dict, side: str | None = None) -> bool:
    for key, value in tags.items():
        if key not in _REQUIRED:
            if not side or not key.endswith(":" + side):
                continue
            key = key.rsplit(":", 1)[0]
            if key not in _REQUIRED:
                continue
        if key == "width" and not side and not tags.get("barrier"):
            continue  # e.g. a crossing node's width is not a carriageway limit
        if _limit(value, key.startswith("maxweight")) < _REQUIRED[key]:
            return False
    return True
