"""Independent, snapshot-specific calendar oracle, not a second routing engine.

Expand raw OSM tags to minute bit sets (Monday=0). Only accept forms found in
the reference extract: unexpected inputs need manual review, not a silent pass.
This module intentionally imports no production rule/clock code.
"""
import re
from functools import cache

DAY = 1440
WEEK = 7 * DAY
ALL = (1 << WEEK) - 1
DAYS = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")


def _clock(value):
    hour, _, minute = value.partition(":")
    assert 0 <= int(minute or "0") < 60 and int(hour) <= 24, value
    return 60 * int(hour) + int(minute or "0")


@cache
def times(raw: str) -> tuple[int, int]:
    """Return minutes definitely active and minutes possibly active."""
    if not raw:
        return ALL, ALL
    normalized = "".join(raw.split()).strip("()").replace("~", "-")
    certain = possible = off = 0
    holiday_off = False
    for clause in re.split(r";|(?<=\d),(?=PH)", normalized):
        if clause == "!PH":
            clause = "PHoff"
        split = re.search(r"\d|off|$", clause).start()
        days = set() if split else set(range(7))
        holiday = False
        for selector in clause[:split].split(",") if split else []:
            if selector in {"PH", "SH"}:
                holiday = True
                continue
            span = selector.split("-")
            days.update(range(DAYS.index(span[0]), DAYS.index(span[-1]) + 1))
        if clause[split:] == "off":
            holiday_off |= holiday
            for day in days:
                off |= ((1 << DAY) - 1) << (day * DAY)
            continue
        for period in (clause[split:] or "00:00-24:00").split(","):
            start, end = map(_clock, period.split("-"))
            assert start != end and start < DAY and end <= DAY, raw
            for day in range(7):
                if day not in days and not holiday:
                    continue
                length = (end - start) % DAY or DAY
                span = ((1 << length) - 1) << (day * DAY + start)
                span = (span & ALL) | (span >> WEEK)
                possible |= span
                if day in days:
                    certain |= span
    assert possible, raw
    return (0 if holiday_off else certain & ~off), possible & ~off


def turn(tags: dict) -> tuple[str | None, int]:
    """This release has at most one distinct applicable action per relation."""
    assert tags["type"] in {"restriction", "restriction:motor_vehicle"}
    if "motorcar" in tags.get("except", "").split(";"):
        return None, 0
    base = tags.get("restriction:motorcar", tags.get("restriction"))
    condition = tags.get("restriction:motorcar:conditional", tags.get("restriction:conditional"))
    if not base and not condition:
        assert set(tags) & {"restriction:hgv", "restriction:motorcycle", "restriction:hgv:conditional"}
        return None, 0
    window = tags.get("opening_hours") or tags.get("hour_on") or tags.get("hours_on") or ""
    if "hour_off" in tags:
        pairs = zip(tags["hour_on"].split(";"), tags["hour_off"].split(";"), strict=True)
        legacy = ",".join(f"{a}-{b}" for a, b in pairs)
        assert "opening_hours" not in tags or times(legacy) == times(window)
        window = legacy
    active = times(window)[1] if base else 0
    if condition:
        if all(s.strip().endswith("@ weightrating > 15") for s in condition.split(";")):
            assert not base
            return None, 0
        action, period = map(str.strip, condition.split("@"))
        assert action.startswith(("no_", "only_")) and (not base or action == base)
        return action, active | times(period)[1]
    return base, active


def road(tags: dict, forward: bool) -> int:
    """Calculate closed minutes for each timed direction in this snapshot."""
    keys = ("oneway", "motorcar", "motor_vehicle", "vehicle", "access")
    key, = [k for k in keys if k + ":conditional" in tags]
    if key == "oneway":
        permitted = {"no", "yes" if forward else "-1"}
        base = tags.get("oneway", "no")
    else:
        permitted = {"yes", "permissive"}
        base = next((tags[k] for k in keys[1:] if k in tags), "yes")
    closed = 0 if base in permitted else ALL
    for assignment in re.split(r";(?=\s*[-a-zA-Z]+\s*@)", tags[key + ":conditional"]):
        value, raw = assignment.split("@")
        certain, possible = times(raw)
        if value.strip().lower() in permitted:
            closed &= ~certain
        else:
            closed |= possible
    return closed
