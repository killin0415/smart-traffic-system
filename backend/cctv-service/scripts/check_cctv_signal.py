"""Inspect candidate green starts in one recorded MP4. Never write labels or change calibration."""

import argparse
import math
import sys
import threading
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.capture import BoundedReader
from src.detector import Detections, FrameSampler
from src.phase import Observation, SignalRoiPhaseSource
from src.sources import Frame
from src.state import within_period
from src.taipei_player import SourceError


def inspect(path: Path, roi: list[int]) -> list[float]:
    """Read only local constant-rate recordings, before a camera configuration exists."""
    if not path.is_file():
        raise ValueError(f"missing recording: {path}")
    phase = SignalRoiPhaseSource(roi)
    sampler = FrameSampler()
    starts = []
    with BoundedReader(path, threading.Event()) as reader:
        fps = reader.info.fps
        for i in range(reader.info.count):
            decoded = reader.read()
            if decoded is None:
                raise ValueError("incomplete recording")
            # record_cctv_clip writes fixed-rate MP4. Only offsets are measured;
            # this inspection never connects phases across separate files.
            elapsed = i / fps
            if not sampler.take(elapsed):
                continue
            at = datetime.fromtimestamp(elapsed, UTC)
            frame = Frame(decoded[0], elapsed, at, at, fps)
            for step in phase.feed(Observation(frame, (), Detections([], []))):
                if step.transition == "start":
                    starts.append(step.boundary)
                elif step.transition == "end":
                    print(f"candidate green: {starts[-1]:.3f} to {step.boundary:.3f} s")
    if phase.active:
        print(f"candidate green: {starts[-1]:.3f} s to end (incomplete; do not label)")
    return starts


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument(
        "--roi", nargs=4, required=True, type=int, metavar=("X", "Y", "W", "H")
    )
    parser.add_argument("--cycle-length-s", type=float)
    args = parser.parse_args(argv)
    x, y, w, h = args.roi
    if min(x, y) < 0 or min(w, h) <= 0:
        parser.error("--roi requires nonnegative x, y and positive width, height")
    period = args.cycle_length_s
    if period is not None and not (math.isfinite(period) and period > 0):
        parser.error("--cycle-length-s must be positive and finite")
    print(
        "Inspect the signal and confirm adjacency manually; these are not annotations."
    )
    try:
        starts = inspect(args.video, args.roi)
    except (ValueError, OSError, SourceError) as exc:
        print(f"{args.video}: {exc}", file=sys.stderr)
        return 1
    if len(starts) < 2:
        print(
            "Need at least two green starts in one recording to measure P.",
            file=sys.stderr,
        )
        return 1
    failed = False
    for before, after in pairwise(starts):
        gap = after - before
        message = f"{before:.3f} -> {after:.3f} s: P={gap:.3f} s"
        if period is not None:
            valid = within_period(gap, period)
            failed |= not valid
            message += (
                f" ({'within' if valid else 'outside'} 0.75C < P <= 1.5C, C={period:g})"
            )
        print(message)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
