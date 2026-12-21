"""Annotations and live signal detection are mutually exclusive."""

from collections import deque
from dataclasses import dataclass
from typing import Literal

import cv2

from src.detector import Detections
from src.sources import Frame
from src.tracker import Track


@dataclass(frozen=True)
class Observation:
    frame: Frame
    tracks: tuple[Track, ...]
    detections: Detections


@dataclass(frozen=True)
class Step:
    sample: Observation
    transition: Literal["start", "end"] | None = None
    boundary: float | None = None
    cycle_idx: int | None = None


class AnnotationPhaseSource:
    def __init__(self, labels):
        self.edges = deque(
            (offset, kind, label.cycle_idx)
            for label in labels
            for offset, kind in [
                (label.green_start_s, "start"),
                (label.green_end_s, "end"),
            ]
        )

    def feed(self, sample: Observation) -> list[Step]:
        frame = sample.frame
        # The final frame occupies the interval up to the file's duration.
        until = frame.clip.duration_s if frame.last else frame.elapsed_s
        steps = []
        while self.edges and self.edges[0][0] <= until + 1e-8:
            offset, kind, idx = self.edges.popleft()
            steps.append(Step(sample, kind, offset, idx))
        return steps or [Step(sample)]


class SignalRoiPhaseSource:
    """Keep the candidate second so both the crossing count and the still
    are cut at the first sample of the stable transition, not a second later.
    """

    def __init__(self, roi):
        if not roi:
            raise ValueError("signal_roi required")
        self.roi = roi
        self.stable = self.candidate = None
        self.pending: list[Observation] = []
        self.active = False

    def feed(self, sample: Observation) -> list[Step]:
        x, y, w, h = self.roi
        crop = sample.frame.bgr[y : y + h, x : x + w]
        if crop.shape[:2] != (h, w):
            raise ValueError("signal_roi is outside the frame")
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        green = (
            cv2.countNonZero(cv2.inRange(hsv, (35, 70, 70), (90, 255, 255))) / (w * h)
            >= 0.15
        )
        if green == self.stable:
            # A flicker was not a phase boundary; retain its vehicle movement.
            steps = [Step(s) for s in self.pending]
            self.pending.clear()
            return [*steps, Step(sample)]
        if self.candidate != green:
            self.pending.clear()  # still finding the initial stable state
            self.candidate = green
        self.pending.append(sample)
        at = self.pending[0].frame.elapsed_s
        if sample.frame.elapsed_s - at < 1 - 1e-8:
            return []
        transition = None
        if self.stable is False and green:
            transition, self.active = "start", True
        elif self.active and not green:
            transition, self.active = "end", False
        self.stable = green
        first, *later = self.pending
        self.pending.clear()
        return [Step(first, transition, at), *(Step(s) for s in later)]
