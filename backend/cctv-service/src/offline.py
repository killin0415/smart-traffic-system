"""Dataset entry points share only integrity checks and per-clip inference."""

import argparse
import threading
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from src.analysis import Analyzer
from src.config import CAMERAS, LABELS, MODEL, REPORTS, SPLITS, clips_dir, load_cameras
from src.cycle import Cycle
from src.dataset import Clip, Label, validate_dataset
from src.detector import VEHICLES
from src.sources import ReplaySource
from src.taipei_player import SourceError


@dataclass(frozen=True)
class Example:
    label: Label
    cycle: Cycle


def options(argv):
    parser = argparse.ArgumentParser()
    for key, value in [
        ("cameras", CAMERAS),
        ("labels", LABELS),
        ("splits", SPLITS),
        ("clips-dir", clips_dir()),
        ("model", MODEL),
        ("reports", REPORTS),
    ]:
        parser.add_argument("--" + key, type=Path, default=value)
    return parser.parse_args(argv)


def dataset(args):
    return validate_dataset(
        load_cameras(args.cameras), args.clips_dir, args.labels, args.splits
    )


def extract(clips: list[Clip]) -> tuple[list[Example], Counter]:
    """Reconstruct every selected cycle. Never silently shrink a denominator."""
    counts = Counter({kind: 0 for kind in VEHICLES.values()})
    examples = []
    analyzers = {}
    for clip in clips:
        sid = clip.session_id
        if clip.camera.camera_id not in analyzers:
            analyzers[clip.camera.camera_id] = Analyzer(clip.camera)
        analyzer = analyzers[clip.camera.camera_id]
        confirmed, results = {}, {}
        try:
            frames = ReplaySource([clip]).frames(
                threading.Event(), once=True, realtime=False
            )
            for frame in frames:
                analysis = analyzer.process(frame)
                if analysis is None:
                    continue
                for track in analysis.sample.tracks:
                    confirmed.setdefault(track.id, track.class_name)
                for cycle, _ in analysis.completed:
                    if cycle.cycle_idx in results:
                        raise ValueError(
                            f"{sid}: duplicate result for {cycle.cycle_idx}"
                        )
                    results[cycle.cycle_idx] = cycle
        except (OSError, SourceError, ValueError) as exc:
            raise ValueError(f"{sid}: failed to read/measure clip: {exc}") from exc
        if set(results) != {item.cycle_idx for item in clip.labels}:
            raise ValueError(f"{sid}: incomplete labelled cycles")
        counts.update(confirmed.values())
        examples.extend(
            Example(label, results[label.cycle_idx]) for label in clip.labels
        )
    return examples, counts
