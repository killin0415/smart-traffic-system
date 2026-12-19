from datetime import timedelta

import numpy as np

from src.cycle import CycleCounter
from src.detector import Detections
from src.phase import Observation, Step
from src.sources import Frame
from src.tracker import Track
from tests.clips import START


def step(t, positions, event=None):
    frame = Frame(
        np.zeros((64, 80, 3), dtype=np.uint8),
        t,
        START + timedelta(days=1, seconds=t),
        START + timedelta(seconds=t),
        10,
    )
    tracks = tuple(
        Track(str(id_), (x - 4, y - 8, x + 4, y), "car")
        for id_, (x, y) in positions.items()
    )
    return Step(Observation(frame, tracks, Detections([], [])), event, t)


def test_only_confirmed_original_upstream_queue_counts_even_when_lost(camera):
    counter = CycleCounter(camera)
    counter.apply(
        step(
            1,
            {
                1: (5, 30),
                2: (10, 30),
                3: (15, 30),
                9: (70, 30),
                8: (20, 44),
                7: (20, 40),
            },
            "start",
        )
    )
    assert counter.original == {"1", "2", "3"}
    counter.apply(step(2, {1: (5, 42), 2: (10, 40), 4: (20, 30)}))
    result = counter.apply(step(3, {1: (5, 15), 2: (10, 43), 4: (20, 30)}, "end"))
    assert result.queued_at_green_start == 3
    assert result.crossed_during_green == 2
    assert result.remaining_at_green_end == 1 and result.remaining_ratio == 1 / 3
    assert result.media_start == START + timedelta(seconds=1)
    assert result.green_start == START + timedelta(days=1, seconds=1)
    assert result.original == {"1", "2", "3"} and not counter.original


def test_warmup_and_empty_queue(camera):
    counter = CycleCounter(camera)
    counter.apply(step(0.8, {1: (5, 30)}, "start"))
    assert counter.apply(step(2, {}, "end")) is None
    counter.reset()
    counter.apply(step(1, {}, "start"))
    result = counter.apply(step(2, {1: (5, 30)}, "end"))
    assert (
        result.remaining_ratio
        == result.queued_at_green_start
        == result.remaining_at_green_end
        == 0
    )


def test_no_cross_segment_ids_or_incomplete_cycles(camera):
    counter = CycleCounter(camera)
    assert counter.apply(step(4, {}, "end")) is None
    counter.apply(step(7, {1: (5, 30)}, "start"))
    counter.reset()
    assert counter.apply(step(2, {1: (5, 45)}, "end")) is None
    counter.apply(step(3, {1: (5, 30)}, "start"))
    result = counter.apply(step(4, {}, "end"))
    assert result.remaining_at_green_end == 1
