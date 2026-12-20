"""Ordinary passenger car. Never use exceptions for buses, taxis or deliveries."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from .schedule import conditional, heavy_only, schedule_matches, uncertain

CAR_ROAD_CLASSES = frozenset({
    "motorway", "motorway_link", "trunk", "trunk_link",
    "primary", "primary_link", "secondary", "secondary_link",
    "tertiary", "tertiary_link", "unclassified", "residential",
    "living_street", "service", "road",
})
_MODES = ("motorcar", "motor_vehicle", "vehicle")
_PUBLIC = {"yes", "permissive", "designated"}
_SPECIAL = {
    "driveway", "parking_aisle", "drive-through", "emergency_access", "emergency",
    "driving_exercise", "driving_learning", "slipway",
}


def _values(tags: dict, keys, default: str, when: datetime | None) -> set[str]:
    """Instantaneous possible values. None at import takes the union across time."""
    options = {default}
    for key in reversed(keys):
        if tags.get(key):
            options = {tags[key].lower().strip()}
        for value, expr in conditional(tags.get(key + ":conditional", "")):
            match = schedule_matches(expr, when) if when is not None else None
            if match:
                options = {value}
            elif match is None:
                options.add(value)
    return options


def allows_car(tags: dict, forward: bool, when: datetime | None = None) -> bool:
    if (tags.get("highway") not in CAR_ROAD_CLASSES or tags.get("service") in _SPECIAL
            or tags.get("area") == "yes"):
        return False
    side = "forward" if forward else "backward"
    keys = [k for mode in (*_MODES, "access") for k in (mode + ":" + side, mode)]
    access = _values(tags, keys, "yes", when)
    default_oneway = tags.get("highway") == "motorway" or tags.get("junction") == "roundabout"
    directions = _values(tags, ["oneway:" + mode for mode in _MODES] + ["oneway"],
                         "yes" if default_oneway else "no", when)
    ok = {"no", "0", "false"} | ({"yes", "true", "1"} if forward else {"-1", "reverse"})
    if when is None:
        return bool(access & _PUBLIC) and bool(directions & ok)
    return access <= _PUBLIC and directions <= ok


def timed_access(tags: dict) -> bool:
    return any(key.endswith(":conditional") and key.split(":")[0] in (*_MODES, "access", "oneway")
               for key in tags)


def barrier_blocks(tags: dict, when: datetime | None = None) -> bool:
    default = "no" if tags.get("barrier") in {
        "block", "bollard", "bus_trap", "cycle_barrier", "gate", "lift_gate", "swing_gate",
        "chain", "jersey_barrier", "stile", "wall", "fence", "debris", "planter", "bump_gate",
    } else "yes"
    return not _values(tags, (*_MODES, "access"), default, when) <= _PUBLIC


@dataclass(frozen=True)
class TurnRule:
    base: str | None = None
    window: str = ""
    overrides: tuple[tuple[str, str], ...] = ()

    @property
    def kinds(self) -> set[str]:
        return {k for k in [self.base, *(item[0] for item in self.overrides)] if k and k != "none"}

    @property
    def conservative(self) -> bool:
        return uncertain(self.window) or any(uncertain(expr) for _, expr in self.overrides)

    def active_kinds(self, when: datetime) -> set[str]:
        active = set()
        if self.base and self.base != "none" and (
            not self.window or schedule_matches(self.window, when) is not False
        ):
            active.add(self.base)
        for kind, expr in self.overrides:
            match = schedule_matches(expr, when)
            if match:
                active.clear()
            if match is not False and kind != "none":
                active.add(kind)
        return active


def car_restriction(tags: dict) -> TurnRule:
    mode = tags.get("type", "restriction").partition(":")[2]
    if mode and mode not in _MODES:
        return TurnRule()
    if set(re.split(r"[,;\s]+", tags.get("except", "").lower())).intersection(_MODES):
        return TurnRule()
    keys = ["restriction:" + m for m in _MODES] + ["restriction"]
    base = None
    overrides = ()
    for key in keys:
        if not overrides:
            overrides = conditional(tags.get(key + ":conditional", ""))
        if tags.get(key):
            base = tags[key].strip().lower()
            break
    window = tags.get("opening_hours", "")
    start = tags.get("hour_on") or tags.get("hours_on")
    if not window and start:
        end = tags.get("hour_off")
        if end:
            starts, ends = start.split(";"), end.split(";")
            window = ",".join(f"{a}-{b}" for a, b in zip(starts, ends)) if len(starts) == len(ends) else "unknown"
        else:
            window = start
    if tags.get("day_on"):
        window = f"{tags['day_on']}-{tags.get('day_off', tags['day_on'])} {window}".strip()
    return TurnRule(base, window, tuple((k, expr) for k, expr in overrides if not heavy_only(expr)))
