"""Inspect candidate green starts in one recorded MP4. Never write labels or change calibration."""

import argparse
import json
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


def _capture_offsets(path: Path, count: int) -> list[int] | None:
    """Use recorded presentation times only if every written frame is covered."""
    sidecar = path.with_suffix(".json")
    if not sidecar.exists():
        return None
    meta = json.loads(sidecar.read_text(encoding="utf-8-sig"))
    if not isinstance(meta, dict):
        raise ValueError("expected a JSON object in recording sidecar")  # noqa: TRY004 - invalid file contents
    # A paced timeline can look continuous after the live reader re-anchors
    # a broken stream clock. Do not certify adjacency across that repair.
    if "capture_time_estimated" in meta:
        if meta["capture_time_estimated"] is not False:
            raise ValueError("estimated capture time; cannot verify adjacent greens")
        if "capture_offsets_us" not in meta:
            raise ValueError("missing capture_offsets_us for recorded capture clock")
    elif "capture_offsets_us" in meta:
        print("Legacy offsets: clock repairs not tracked; verify manually.")
    else:
        return None  # legacy constant-rate recording
    offsets = meta["capture_offsets_us"]
    if (
        meta.get("session_id") != path.stem
        or not isinstance(offsets, list)
        or not offsets
        or len(offsets) != count
        or any(type(t) is not int or not 0 <= t <= 150_000_000 for t in offsets)
        or offsets[0] != 0
        or any(b <= a for a, b in pairwise(offsets))
    ):
        raise ValueError(
            "capture_offsets_us must match this recording and increase from zero"
        )
    gap = max((b - a for a, b in pairwise(offsets)), default=0)
    # A blind interval as long as the phase debounce can hide a transition.
    if gap >= 1_000_000:
        raise ValueError(
            f"capture gap of {gap / 1_000_000:.3f} s; cannot verify adjacent greens"
        )
    return offsets


def inspect(path: Path, roi: list[int]) -> list[float]:
    """Read only local constant-rate recordings, before a camera configuration exists."""
    if not path.is_file():
        raise ValueError(f"missing recording: {path}")
    phase = SignalRoiPhaseSource(roi)
    sampler = FrameSampler()
    starts = []
    with BoundedReader(path, threading.Event()) as reader:
        fps = reader.info.fps
        offsets = _capture_offsets(path, reader.info.count)
        if offsets is None:
            print(
                "MP4 time only: no recorded capture offsets; check for missing frames."
            )
        else:
            print("Using capture presentation time, not MP4 annotation offsets.")
        for i in range(reader.info.count):
            decoded = reader.read()
            if decoded is None:
                raise ValueError("incomplete recording")
            elapsed = i / fps if offsets is None else offsets[i] / 1_000_000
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
