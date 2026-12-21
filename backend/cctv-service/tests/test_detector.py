from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from src.detector import Detector, FrameSampler


def test_vehicle_classes_coordinates_threshold_and_person_separation():
    boxes = SimpleNamespace(
        xyxy=np.array([[1, 2, 9, 12]] * 8),
        cls=np.array([0, 2, 3, 5, 7, 1, 2, 2]),
        conf=np.array([0.8, 0.3, 0.9, 0.7, 0.65, 0.99, 0.29, 0.2]),
    )
    model = Mock()
    model.predict.return_value = [SimpleNamespace(boxes=boxes)]
    frame = np.zeros((16, 16, 3), dtype=np.uint8)
    result = Detector(model).detect(frame)
    assert result.persons == [(1, 2, 9, 12)]
    assert result.vehicles == [
        ([1, 2, 8, 10], 0.3, "car"),
        ([1, 2, 8, 10], 0.9, "motorcycle"),
        ([1, 2, 8, 10], 0.7, "bus"),
        ([1, 2, 8, 10], 0.65, "truck"),
    ]
    opts = model.predict.call_args.kwargs
    assert opts["conf"] == 0.3 and set(opts["classes"]) == {0, 2, 3, 5, 7}


def test_30fps_to_5_and_reset(monkeypatch):
    monkeypatch.setenv("CCTV_PROCESS_FPS", "5")
    sampler = FrameSampler()
    assert [i for i in range(60) if sampler.take(i / 30)] == list(range(0, 60, 6))
    sampler.reset()
    assert sampler.take(0)
    assert not sampler.take(0.05)
    assert sampler.take(0.43)
    assert not sampler.take(0.44)
    monkeypatch.setenv("CCTV_PROCESS_FPS", "nan")
    with pytest.raises(ValueError):
        FrameSampler()
