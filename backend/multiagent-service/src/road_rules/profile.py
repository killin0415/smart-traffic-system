"""Ordinary passenger car. Never use exceptions for buses, taxis or deliveries."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from .clearance import fits_car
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
# Some local ways lack access tags and identify their exclusive use only
# in the label. Do not exclude ordinary mixed traffic or turn-only lanes.
_EXCLUSIVE = re.compile(
    r"(?:機慢車|(?<!汽)機車|自行車)(?:迴轉|入口車|加油)?(?:專用|道)"
    r"|(?:公車|大客車|巴士|計程車|洗車|接客|教職人員)專用"
    r"|停車場(?:出入口|[出入]口|聯絡道|$)|(?:汽|機)車出入口"
    r"|\b(?:motorcycles?|scooters?|buses|bus|taxis?)\s+(?:only|exclusive)\b",
    re.IGNORECASE,
)


_SERVICE_ONLY = re.compile(
    r"洗車道\d*$|加油站$|步道$|私人通道|社區內$|維修路線$|裝載車道$"
    r"|計程車(?:排班通道|道)$|(?:大樓|醫院)(?:出)?車道(?:入口)?$"
)


def _access_value(tags: dict, value: str) -> str:
    # A few nonstandard motorcar tags contain pipe-separated lane values.
    # For mixed grants require a single direction, explicit public lanes
    # and matching counts. A separate cycle lane may be the extra 'no'.
    if "|" not in value:
        return value
    lanes = [v.strip() for v in value.split("|")]
    values = set(lanes)
    if values <= _PUBLIC:
        return "yes"
    count = tags.get("lanes")
    extra_cycle = ((tags.get("cycleway:right") == "lane" and lanes[-1] == "no")
                   or (tags.get("cycleway:left") == "lane" and lanes[0] == "no"))
    if (tags.get("oneway") in {"yes", "1", "true", "-1"} and values & _PUBLIC
            and values <= _PUBLIC | {"no"}
            and (count == str(len(lanes)) or extra_cycle and count == str(len(lanes) - 1))):
        return "yes"
    return value


def _values(tags: dict, keys, default: str, when: datetime | None) -> set[str]:
    """Instantaneous possible values. None at import takes the union across time."""
    options = {default}
    for key in reversed(keys):
        if tags.get(key):
            value = tags[key].lower().strip()
            options = {value if key.startswith("oneway") else _access_value(tags, value)}
        for value, expr in conditional(tags.get(key + ":conditional", "")):
            match = schedule_matches(expr, when) if when is not None else None
            if match:
                options = {value}
            elif match is None:
                options.add(value)
    return options


def _all_lanes_closed(tags: dict, side: str) -> bool:
    # Check a direction as a whole; do not infer a turn from turn:lanes.
    # A blank lane inherits the road's access, and a specific car grant
    # takes precedence over a less specific blanket lane restriction.
    for mode in (*_MODES, "access"):
        values = tags.get(f"{mode}:lanes:{side}", tags.get(f"{mode}:lanes"))
        if values:
            return all(value.strip().lower() not in _PUBLIC | {""} for value in values.split("|"))
        if mode in tags or f"{mode}:{side}" in tags:
            break
    return False


def allows_car(tags: dict, forward: bool, when: datetime | None = None) -> bool:
    if (tags.get("highway") not in CAR_ROAD_CLASSES or tags.get("service") in _SPECIAL
            or tags.get("area") == "yes" or _EXCLUSIVE.search(tags.get("name", ""))
            or _EXCLUSIVE.search(tags.get("name:en", ""))):
        return False
    side = "forward" if forward else "backward"
    if tags["highway"] == "service" and (
        "sac_scale" in tags or _SERVICE_ONLY.search(tags.get("name", ""))
    ):
        return False
    if _all_lanes_closed(tags, side) or not fits_car(tags, side):
        return False
    keys = [k for mode in (*_MODES, "access") for k in (mode + ":" + side, mode)]
    dedicated_service = tags["highway"] == "service" and any(
        tags.get(k) == "designated" for k in ("bus", "emergency", "motorcycle", "moped")
    )
    access = _values(tags, keys, "no" if dedicated_service else "yes", when)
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
    if not fits_car(tags):
        return True
    if tags.get("barrier") and tags.get("locked") == "yes":
        return True
    default = "yes" if tags.get("barrier") in {
        None, "no", "entrance", "toll_booth", "height_restrictor", "cattle_grid", "border_control",
    } else "no"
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
        # A mode-specific exception only overrides a more general conditional
        # *during* its window. Evaluate less specific conditions first.
        if key + ":conditional" in tags:
            clauses = conditional(tags[key + ":conditional"])
            if not clauses or any(not kind or not expr.strip(" ()") or "@" in expr for kind, expr in clauses):
                raise ValueError(f"malformed {key}:conditional")
            overrides = clauses + overrides
        if key in tags:
            base = tags[key].strip().lower()
            if not base:
                raise ValueError(f"missing {key} action")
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
