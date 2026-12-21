"""One feature extractor shared by service, dev fitting and held-out evaluation."""

from dataclasses import dataclass

from src.config import Camera
from src.cycle import Cycle, CycleCounter
from src.detector import Detector, FrameSampler
from src.phase import AnnotationPhaseSource, Observation, SignalRoiPhaseSource
from src.sources import Frame
from src.tracker import Tracker


@dataclass(frozen=True)
class Analysis:
    sample: Observation
    original: frozenset[str]
    completed: list[tuple[Cycle, Observation]]


class Analyzer:
    def __init__(self, camera: Camera, *, detector=None, tracker=None):
        self.camera = camera
        self.sampler = FrameSampler()
        self.detector = detector or Detector()
        self.tracker = tracker or Tracker(self.sampler.fps)
        self.counter = CycleCounter(camera)
        self.phase = None

    def process(self, frame: Frame) -> Analysis | None:
        if frame.first:
            if self.phase is not None:
                self.tracker.reset()
            self.counter.reset()
            self.sampler.reset()
            self.phase = (
                AnnotationPhaseSource(frame.clip.labels)
                if frame.clip is not None
                else SignalRoiPhaseSource(self.camera.signal_roi)
            )
        if not self.sampler.take(frame.elapsed_s) and not (
            frame.last
            and isinstance(self.phase, AnnotationPhaseSource)
            and self.phase.edges
        ):
            return None
        detections = self.detector.detect(frame.bgr)
        tracks = self.tracker.update(detections.vehicles, frame.bgr)
        sample = Observation(frame, tracks, detections)
        completed = []
        for step in self.phase.feed(sample):
            cycle = self.counter.apply(step)
            if cycle is not None:
                completed.append((cycle, step.sample))
        return Analysis(sample, self.counter.original, completed)
