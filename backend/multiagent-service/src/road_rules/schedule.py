"""Weekly Taipei restrictions. Unknown conditions are not grants of access."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache

TAIPEI = timezone(timedelta(hours=8))
_DAYS = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
_CLOCK = re.compile(r"(\d{1,2})(?::(\d{2}))?")


def _minute(value: str) -> int:
    match = _CLOCK.fullmatch(value)
    if not match:
        raise ValueError
    hour, minute = int(match[1]), int(match[2] or 0)
    if minute > 59 or hour * 60 + minute > 1440:
        raise ValueError
    return hour * 60 + minute


def _days(value: str) -> set[int]:
    days = set()
    for item in value.split(","):
        a, _, b = item.partition("-")
        start, end = _DAYS.index(a), _DAYS.index(b or a)
        days.update((start + n) % 7 for n in range((end - start) % 7 + 1))
    return days


def _unwrap(expr: str) -> str:
    expr = expr.strip()
    if expr.startswith("(") and expr.endswith(")"):
        return expr[1:-1].strip()
    return expr  # never repair malformed conditions into grants


@lru_cache(maxsize=1024)
def _windows(expr: str):
    """Compile weekly windows and optional PH/SH selectors. No ignored suffixes."""
    expr = re.sub(r"\s*([,:;~-])\s*", r"\1", _unwrap(expr)).replace("~", "-")
    if expr == "24/7":
        expr = "00:00-24:00"
    windows = []
    off_days = set()
    holiday_off = False
    try:
        for clause in re.split(r";|(?<=\d),(?=[A-Z!])", expr):
            if clause == "!PH":
                clause = "PH off"
            match = re.fullmatch(r"([A-Za-z,-]+)?\s*([\d:,-]+|off)?", clause)
            if not match or not clause:
                return None
            names = (match[1] or "").split(",")
            holiday = bool(set(names) & {"PH", "SH"})
            ordinary = [v for v in names if v not in {"PH", "SH"}]
            days = set(range(7)) if not match[1] else set()
            if match[1] and ordinary:
                days = _days(",".join(ordinary))
            if match[2] == "off":
                off_days.update(days)
                holiday_off |= holiday
                continue
            for period in (match[2] or "00:00-24:00").split(","):
                a, b = period.split("-")
                start, end = _minute(a), _minute(b)
                if start == end or start == 1440:
                    return None
                windows.append((days, holiday, start, end))
    except ValueError:
        return None
    return (windows, off_days, holiday_off) if windows else None


def heavy_only(expr: str) -> bool:
    return bool(re.fullmatch(r"weightrating\s*>\s*15", _unwrap(expr)))


def uncertain(expr: str) -> bool:
    """Report conservative decisions in the per-relation audit."""
    return bool(expr and not heavy_only(expr)
                and (_windows(expr) is None or re.search(r"\b(?:PH|SH)\b", expr)))


def schedule_matches(expr: str, when: datetime) -> bool | None:
    """True/False for a known match/non-match. None means indeterminate."""
    if heavy_only(expr):
        return False
    parsed = _windows(expr)
    if parsed is None:
        return None
    local = when.astimezone(TAIPEI)
    day, minute = local.weekday(), local.hour * 60 + local.minute
    windows, off_days, holiday_off = parsed
    if day in off_days:
        return False
    possible = False
    for days, holiday, start, end in windows:
        if start < end:
            if not start <= minute < end:
                continue
            start_day = day
        elif minute >= start:
            start_day = day
        elif minute < end:
            start_day = (day - 1) % 7
        else:
            continue
        if start_day in days:
            return None if holiday_off else True
        possible |= holiday
    return None if possible else False


def conditional(value: str) -> tuple[tuple[str, str], ...]:
    """Separate assignments, not semicolons internal to opening hours."""
    if not value:
        return ()
    result = []
    for part in re.split(r";\s*(?=[-\w]+\s*@)", value):
        kind, _, expr = part.partition("@")
        result.append((kind.strip().lower(), expr.strip()))
    return tuple(result)
