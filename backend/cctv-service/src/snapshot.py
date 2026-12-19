"""Only publish annotated, redacted JPEGs. No raw frame enters the HTTP cache."""

import math
import threading

import cv2
import numpy as np

from src.config import Camera
from src.detector import Detections
from src.phase import Observation


def redact(pixels: np.ndarray, detections: Detections) -> np.ndarray:
    image = pixels.copy()
    height, width = image.shape[:2]
    regions = list(detections.persons)
    for (x, y, w, h), _, _ in detections.vehicles:
        regions.append((x, y + h * 0.65, x + w, y + h))
    for x1, y1, x2, y2 in regions:
        left, top = max(0, math.floor(x1)), max(0, math.floor(y1))
        right, bottom = min(width, math.ceil(x2)), min(height, math.ceil(y2))
        if left >= right or top >= bottom:
            continue
        roi = image[top:bottom, left:right]
        sigma = max(4, min(roi.shape[:2]) / 4)
        roi[:] = cv2.GaussianBlur(roi, (0, 0), sigma)
    return image


def render(camera: Camera, sample: Observation, original) -> bytes:
    image = redact(sample.frame.bgr, sample.detections)
    cv2.polylines(image, [np.int32(camera.lane_polygon)], True, (235, 195, 60), 2)
    cv2.line(image, *camera.stop_line, (0, 90, 255), 3)
    for track in sample.tracks:
        left, top, right, bottom = map(round, track.box)
        queued = track.id in original
        color = (0, 210, 255) if queued else (115, 230, 140)
        cv2.rectangle(image, (left, top), (right, bottom), color, 2)
        label = ("Q " if queued else "") + track.id
        cv2.putText(
            image,
            label,
            (left, max(top - 3, 12)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            color,
            1,
        )
    ok, encoded = cv2.imencode(".jpg", image)
    if not ok:
        raise ValueError("cannot encode snapshot")
    return encoded.tobytes()


class SnapshotStore:
    def __init__(self):
        self.lock = threading.Lock()
        self.clear()

    def clear(self):
        with self.lock:
            self.latest = self.decision = None

    def update(self, latest: bytes, decision: tuple[str, bytes] | None = None):
        with self.lock:
            self.latest = latest
            if decision is not None:
                self.decision = decision

    def get(self, observed_at: str | None = None) -> bytes | None:
        with self.lock:
            if observed_at is None:
                return self.latest
            if self.decision and observed_at == self.decision[0]:
                return self.decision[1]
            return None
