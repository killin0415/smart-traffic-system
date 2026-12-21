import numpy as np

from src.cycle import CycleCounter
from src.dataset import Label
from src.phase import AnnotationPhaseSource, SignalRoiPhaseSource
from tests.clips import row
from tests.test_cycle import step


def obs(t, green, positions=None):
    sample = step(t, positions or {}).sample
    if green:
        sample.frame.bgr[:10, 60:70] = np.array([0, 255, 0], dtype=np.uint8)
    return sample


def changes(phase, samples):
    return [
        (event.transition, event.boundary)
        for sample in samples
        for event in phase.feed(sample)
        if event.transition
    ]


def test_labels_exact_media_time_no_roi_fallback():
    label = Label(**row(green_start_s=1.1, green_end_s=2.5))
    samples = [obs(i / 5, True) for i in range(16)]
    assert changes(AnnotationPhaseSource([label]), samples) == [
        ("start", 1.1),
        ("end", 2.5),
    ]
    assert changes(AnnotationPhaseSource([]), samples) == []


def test_initial_green_and_flickering_do_not_count(camera):
    phase = SignalRoiPhaseSource(camera.signal_roi)
    assert (
        changes(
            phase,
            [obs(0, True), obs(1, True), obs(3, True), obs(4, False), obs(5, False)],
        )
        == []
    )
    assert (
        changes(phase, [obs(5.1, True), obs(5.8, False), obs(6, True), obs(6.3, False)])
        == []
    )
    assert changes(phase, [obs(8, True), obs(8.9, True)]) == []
    assert changes(phase, [obs(9, True)]) == [("start", 8)]
    assert changes(phase, [obs(10, False), obs(11, False)]) == [("end", 10)]


def test_rewind_uses_first_tracks_and_crossings_not_confirmation_frame(camera):
    phase = SignalRoiPhaseSource(camera.signal_roi)
    counter = CycleCounter(camera)
    samples = [
        obs(0, False),
        obs(1, False),
        obs(2, True, {1: (5, 30), 2: (10, 30)}),
        obs(2.5, True, {1: (5, 45)}),
        obs(3, True, {3: (20, 30)}),
        obs(4, False, {2: (10, 30)}),
        obs(4.5, False, {2: (10, 50)}),
        obs(5, False),
    ]
    results = [
        result for s in samples for e in phase.feed(s) if (result := counter.apply(e))
    ]
    (result,) = results
    assert result.original == {"1", "2"} and result.remaining_at_green_end == 1
    assert result.green_start == samples[2].frame.wall_time
    assert result.green_end == samples[5].frame.wall_time


def test_false_end_candidate_does_not_erase_crossings(camera):
    phase = SignalRoiPhaseSource(camera.signal_roi)
    counter = CycleCounter(camera)
    samples = [
        obs(0, False),
        obs(1, False),
        obs(2, True, {1: (5, 30)}),
        obs(3, True),
        obs(4, False, {1: (5, 50)}),
        obs(4.5, True),
        obs(5, False),
        obs(6, False),
    ]
    (result,) = [
        result for s in samples for e in phase.feed(s) if (result := counter.apply(e))
    ]
    assert result.remaining_at_green_end == 0
