import cv2
import numpy as np

from src.detector import Detections
from src.snapshot import SnapshotStore, redact, render
from tests.test_cycle import step


def test_blurs_people_and_vehicle_bottom_even_before_confirmation(camera):
    sample = step(3, {1: (22, 35)}).sample
    pixels = sample.frame.bgr
    pixels[:] = np.random.default_rng(123).integers(
        0, 255, pixels.shape, dtype=np.uint8
    )
    detections = Detections(
        [([20, 10, 20, 40], 0.6, "car")], [(1, 1, 12, 13), (-50, -50, -1, -1)]
    )
    original = pixels.copy()
    result = redact(pixels, detections)
    assert np.array_equal(pixels, original)
    assert not np.array_equal(result[2:12, 2:11], pixels[2:12, 2:11])
    assert not np.array_equal(result[36:50, 20:40], pixels[36:50, 20:40])
    assert np.array_equal(result[10:36, 20:40], pixels[10:36, 20:40])
    assert np.array_equal(result[-1], pixels[-1])
    jpg = render(camera, sample, {"1"})
    assert jpg != render(camera, sample, set())
    assert (
        cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR).shape
        == pixels.shape
    )


def test_latest_and_decision_are_independent():
    store = SnapshotStore()
    assert store.get() is None and store.get("a") is None
    store.update(b"live", ("a", b"first"))
    store.update(b"next")
    assert store.get() == b"next" and store.get("a") == b"first"
    store.update(b"later", ("b", b"second"))
    assert store.get("a") is None and store.get("b") == b"second"
    store.clear()
    assert store.get() is store.get("b") is None
