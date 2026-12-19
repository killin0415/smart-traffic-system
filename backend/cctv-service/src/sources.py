"""Real-time playlist replay and one-shot live segments."""

import math
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import numpy as np

from src.capture import BoundedReader, SegmentComplete
from src.config import LABELS, duration
from src.dataset import Clip, load_playlist
from src.taipei_player import SourceError, Stopped, StreamOpenFailed


def utcnow():
    return datetime.now(UTC)


@dataclass(frozen=True)
class Frame:
    bgr: np.ndarray
    elapsed_s: float
    wall_time: datetime
    media_time: datetime
    fps: float
    clip: Clip | None = None
    loop: int = 0
    first: bool = False
    last: bool = False


def _check_info(clip, info):
    if (
        info.count <= 0
        or not math.isclose(clip.fps, info.fps, rel_tol=0.001)
        or (info.width, info.height) != (clip.width, clip.height)
        or abs(info.count / info.fps - clip.duration_s) > 1 / info.fps + 1e-6
    ):
        raise StreamOpenFailed(f"{clip.session_id}: video/sidecar metadata mismatch")


def preflight(camera, session_ids, root=None, labels_path=LABELS):
    """Check the whole replacement before touching the current source."""
    clips = load_playlist(camera, session_ids, root, labels_path)
    for clip in clips:
        try:
            with BoundedReader(clip.path, threading.Event()) as reader:
                _check_info(clip, reader.info)
                if reader.read() is None:
                    raise StreamOpenFailed("no first frame")
        except SourceError as exc:
            raise ValueError(f"{clip.session_id}: {exc}") from exc
    return clips


class ReplaySource:
    def __init__(
        self,
        clips,
        *,
        reader=BoundedReader,
        clock=time.monotonic,
        wall=utcnow,
        wait=None,
    ):
        if not clips:
            raise ValueError("empty playlist")
        self.clips = clips
        self.reader = reader
        self.clock = clock
        self.wall = wall
        self.wait = wait

    def frames(self, stop, *, once=False, realtime=True):
        """One pass without sleeps is used for offline feature extraction."""
        wait = self.wait or stop.wait
        loop = 0
        base = None
        while not stop.is_set():
            for clip in self.clips:
                with self.reader(clip.path, stop) as reader:
                    _check_info(clip, reader.info)
                    if base is None:
                        base = self.clock()
                    previous = -1
                    for i in range(reader.info.count):
                        decoded = reader.read()
                        if decoded is None:
                            raise StreamOpenFailed(
                                f"{clip.session_id}: incomplete video"
                            )
                        bgr, pts = decoded
                        if not math.isfinite(pts) or pts <= previous or pts < 0:
                            pts = i / reader.info.fps
                        if pts >= clip.duration_s + 1 / clip.fps:
                            raise StreamOpenFailed(
                                f"{clip.session_id}: invalid timestamp"
                            )
                        previous = pts
                        if realtime and wait(max(0, base + pts - self.clock())):
                            raise Stopped()
                        yield Frame(
                            bgr,
                            pts,
                            self.wall(),
                            clip.started_at + timedelta(seconds=pts),
                            clip.fps,
                            clip,
                            loop,
                            i == 0,
                            i + 1 == reader.info.count,
                        )
                base += clip.duration_s
                if realtime and wait(max(0, base - self.clock())):
                    raise Stopped()
            if once:
                return
            loop += 1


class LiveSegmentSource:
    def __init__(
        self,
        ccd_id,
        duration_s,
        *,
        reader=BoundedReader,
        clock=time.monotonic,
        wall=utcnow,
    ):
        self.duration_s = duration(duration_s)
        self.ccd_id = ccd_id
        self.reader = reader
        self.clock = clock
        self.wall = wall
        self.completed = False

    def frames(self, stop):
        start = None
        deadline = None
        with self.reader(self.ccd_id, stop, live=True) as reader:
            while True:
                try:
                    decoded = reader.read(deadline)
                except SegmentComplete:
                    self.completed = True
                    return
                if decoded is None:  # Only for an explicitly verified natural end.
                    return
                bgr, _ = decoded
                now = self.clock()
                first = start is None
                if first:
                    start = now
                    deadline = start + self.duration_s
                wall = self.wall()
                yield Frame(bgr, now - start, wall, wall, reader.info.fps, first=first)
