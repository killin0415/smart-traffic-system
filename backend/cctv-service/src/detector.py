"""CPU predictions; people are redaction targets only, never vehicle tracks."""

import os
from dataclasses import dataclass

from src.config import positive_env

VEHICLES = {2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}
CONFIDENCE = 0.3
Box = tuple[float, float, float, float]  # left, top, right, bottom
Detection = tuple[list[float], float, str]  # LTWH, score, class


@dataclass(frozen=True)
class Detections:
    vehicles: list[Detection]
    persons: list[Box]


class FrameSampler:
    def __init__(self, fps=None):
        self.fps = fps or positive_env("CCTV_PROCESS_FPS", 5)
        self.reset()

    def reset(self):
        self.last_slot = -1

    def take(self, elapsed_s: float) -> bool:
        slot = int(elapsed_s * self.fps + 1e-8)
        if slot <= self.last_slot:
            return False
        self.last_slot = slot
        return True


class Detector:
    def __init__(self, model=None):
        if model is None:
            from ultralytics import YOLO

            model = YOLO(os.getenv("YOLO_WEIGHTS", "yolo26n.pt"))
        self.model = model

    def detect(self, image) -> Detections:
        result = self.model.predict(
            image, conf=CONFIDENCE, classes=[0, *VEHICLES], device="cpu", verbose=False
        )[0]
        boxes = result.boxes
        vehicles, people = [], []
        for box, score, cls in zip(
            boxes.xyxy.tolist(), boxes.conf.tolist(), boxes.cls.tolist()
        ):
            if score < CONFIDENCE:
                continue
            x, y, right, bottom = box
            if right <= x or bottom <= y:
                continue
            if cls == 0:
                people.append((x, y, right, bottom))
            elif cls in VEHICLES:
                vehicles.append(([x, y, right - x, bottom - y], score, VEHICLES[cls]))
        return Detections(vehicles, people)
