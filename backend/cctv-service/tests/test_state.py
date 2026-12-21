from datetime import timedelta

import pytest

from src.cycle import Cycle
from src.state import QueueState
from tests.clips import START


def cycle(t, queued=3, crossed=1):
    start = START + timedelta(seconds=t)
    return Cycle(
        start,
        start + timedelta(days=3),
        start + timedelta(days=3, seconds=10),
        frozenset(map(str, range(queued))),
        crossed,
    )


def add(s, t, uncleared=True, c=120, loop=0, source="replay"):
    s.segment(source, loop, c)
    return s.record(cycle(t), uncleared)


@pytest.mark.parametrize(
    "gap,continuous",
    [
        (90, False),
        (90.01, True),
        (125, True),
        (180, True),
        (180.01, False),
        (240, False),
        (0, False),
        (-1, False),
    ],
)
def test_gap_is_open_then_closed_using_media_time(gap, continuous):
    state = QueueState()
    first = add(state, 0)
    assert first["state"] == "queued" and first["cycle_length_s"] is None
    second = add(state, gap)
    assert second["state"] == ("congested" if continuous else "queued")
    assert second["cycle_length_s"] == (gap if continuous else None)
    assert (
        second["consecutive_uncleared"]
        == len(second["cycles"])
        == (2 if continuous else 1)
    )


def test_three_truncate_then_clear_and_offline():
    s = QueueState()
    add(s, 0, c=90)
    two = add(s, 88, c=90)
    assert two["cycle_length_s"] == 88
    three = add(s, 178, c=90)
    assert three["consecutive_uncleared"] == 3 and len(three["cycles"]) == 2
    assert two["cycles"][1] == three["cycles"][0]
    cleared = add(s, 268, False, c=90)
    assert cleared["cycle_length_s"] == 90 and cleared["state"] == "clear"
    assert len(cleared["cycles"]) == 1 and not cleared["cycles"][0]["uncleared"]
    assert cleared["consecutive_uncleared"] == 0
    assert len(add(s, 358, c=90)["cycles"]) == 1
    off = s.offline(cycle(358).green_end)
    assert (
        off["state"] == "offline"
        and off["cycles"] == []
        and off["cycle_length_s"] is None
    )
    assert add(s, 448, c=90)["cycle_length_s"] is None


def test_change_period_lost_cycle_loop_and_new_source():
    s = QueueState()
    add(s, 0)
    for t, c, loop, src in [
        (100, 80, 0, "replay"),
        (260, 80, 0, "replay"),
        (340, 80, 1, "replay"),
        (340, 80, 2, "replay"),
        (420, 80, 2, "live"),
    ]:
        event = add(s, t, c=c, loop=loop, source=src)
        assert event["state"] == "queued" and event["cycle_length_s"] is None
        assert len(event["cycles"]) == 1
    # Even a bridge clip with no samples can change timetables.
    s.segment("live", 2, 120)
    assert add(s, 500, c=80, loop=2, source="live")["state"] == "queued"
