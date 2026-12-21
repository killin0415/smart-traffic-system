"""Count only vehicles present on the upstream side when green begins."""

from dataclasses import dataclass
from datetime import datetime, timedelta

import cv2
import numpy as np

from src.config import WARMUP_S, Camera
from src.phase import Step


@dataclass(frozen=True)
class Cycle:
    media_start: datetime
    green_start: datetime
    green_end: datetime
    original: frozenset[str]
    crossed_during_green: int
    cycle_idx: int | None = None

    @property
    def queued_at_green_start(self):
        return len(self.original)

    @property
    def remaining_at_green_end(self):
        return len(self.original) - self.crossed_during_green

    @property
    def remaining_ratio(self):
        return (
            self.remaining_at_green_end / len(self.original) if self.original else 0.0
        )


class CycleCounter:
    def __init__(self, camera: Camera):
        self.camera = camera
        self.lane = np.asarray(camera.lane_polygon, dtype=np.int32)
        self.upstream = camera.side(camera.upstream_side_point)
        self.reset()

    def reset(self):
        self.start = None
        self.original = frozenset()
        self.crossed = set()

    def apply(self, step: Step) -> Cycle | None:
        sample = step.sample
        frame = sample.frame
        if step.transition == "start":
            self.reset()
            if step.boundary < WARMUP_S:
                return None
            self.start = step
            self.original = frozenset(
                t.id
                for t in sample.tracks
                if self.camera.side(t.point) * self.upstream > 0
                and cv2.pointPolygonTest(self.lane, t.point, False) >= 0
            )
            return None
        if self.start is None:
            return None
        for track in sample.tracks:
            if (
                track.id in self.original
                and self.camera.side(track.point) * self.upstream < 0
            ):
                self.crossed.add(track.id)
        if step.transition != "end":
            return None
        first = self.start.sample.frame
        # Replay uses the labelled instant even if it falls between samples.
        media = first.media_time + timedelta(
            seconds=self.start.boundary - first.elapsed_s
        )
        cycle = Cycle(
            media,
            first.wall_time,
            frame.wall_time,
            self.original,
            len(self.crossed),
            self.start.cycle_idx,
        )
        self.reset()
        return cycle
