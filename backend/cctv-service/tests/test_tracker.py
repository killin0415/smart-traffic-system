"""Exercise the actual packaged MobileNet weights without a network download."""

import numpy as np


def test_packaged_cpu_embedder_can_confirm_a_detection():
    from deep_sort_realtime.deepsort_tracker import DeepSort

    tracker = DeepSort(embedder="mobilenet", n_init=2, half=False, embedder_gpu=False)
    frame = np.zeros((48, 64, 3), dtype=np.uint8)
    detections = [([8, 8, 16, 24], 0.95, "car")]
    tracker.update_tracks(detections, frame=frame)
    tracks = tracker.update_tracks(detections, frame=frame)
    assert len(tracks) == 1 and tracks[0].is_confirmed()


def test_filters_tentative_and_predicted_only_tracks_and_resets():
    from unittest.mock import Mock

    from src.tracker import Tracker

    def track(confirmed=True, missed=0):
        target = Mock(track_id="7", time_since_update=missed)
        target.is_confirmed.return_value = confirmed
        target.get_det_class.return_value = "motorcycle"
        target.to_ltrb.return_value = (2, 3, 10, 25)
        return target

    first, second = Mock(), Mock()
    first.update_tracks.return_value = [track(), track(False), track(missed=1)]
    second.update_tracks.return_value = []
    factory = Mock(side_effect=[first, second])
    tracker = Tracker(5, factory=factory)
    image = np.zeros((64, 64, 3), dtype=np.uint8)
    (item,) = tracker.update([([2, 3, 8, 22], 0.8, "motorcycle")], image)
    assert item.point == (6, 25) and item.id == "7" and item.class_name == "motorcycle"
    options = factory.call_args.kwargs
    assert (options["embedder"], options["max_age"], options["n_init"]) == (
        "mobilenet",
        10,
        2,
    )
    tracker.reset()
    assert not tracker.update([], image)
    assert factory.call_count == 2
