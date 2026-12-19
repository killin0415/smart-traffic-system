"""Inference and training share exactly this feature order and zero-queue rule."""

from pathlib import Path

import joblib

from src.config import MODEL
from src.cycle import Cycle

FEATURE_NAMES = ["remaining_ratio", "crossed_during_green"]


def features(cycle: Cycle):
    return [cycle.remaining_ratio, cycle.crossed_during_green]


class Classifier:
    def __init__(self, path: Path = MODEL):
        self.model = joblib.load(path) if path.is_file() else None

    @property
    def model_loaded(self):
        return self.model is not None

    def predict(self, cycle: Cycle) -> bool:
        if not cycle.queued_at_green_start:
            return False
        if not self.model_loaded:
            raise RuntimeError(
                "missing decision tree; run scripts/train_queue_classifier.py first"
            )
        return bool(self.model.predict([features(cycle)])[0])
