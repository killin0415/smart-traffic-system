"""Real-time playlist replay and one-shot live segments."""

import math
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import numpy as np

from src.capture import BoundedReader, SegmentComplete, record_outcome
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
    estimated_time: bool = False  # live pacing repaired a missing or discontinuous PTS


def _encoder_drift(clip):
    # OpenCV's MP4 writer rounds FPS to the nearest 0.001 Hz.
    return 0.0005 * clip.duration_s + 1e-6  # in frames, not seconds


def _check_info(clip, info):
    if (
        info.count <= 0
        or not math.isclose(clip.fps, info.fps, rel_tol=0.001)
        or (info.width, info.height) != (clip.width, clip.height)
        # The recorder rounds the requested frame count, never a whole frame.
        or abs(info.count - clip.duration_s * info.fps) > 0.5 + _encoder_drift(clip)
        or (
            clip.labels
            and clip.labels[-1].green_end_s * info.fps
            > info.count + _encoder_drift(clip)
        )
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
                with self.reader(clip.path, stop) as reader, record_outcome(stop):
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
                        last = i + 1 == reader.info.count
                        if last and clip.labels:
                            until = pts + (1 + _encoder_drift(clip)) / reader.info.fps
                            if clip.labels[-1].green_end_s > until:
                                raise StreamOpenFailed(
                                    f"{clip.session_id}: incomplete green"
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
                            last,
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
        wait=None,
    ):
        self.duration_s = duration(duration_s)
        self.ccd_id = ccd_id
        self.reader = reader
        self.clock = clock
        self.wall = wall
        self.wait = wait
        self.completed = False

    def frames(self, stop):
        start = None
        deadline = None
        wait = self.wait or stop.wait
        origin_pts = None
        offset = 0.0
        with (
            self.reader(self.ccd_id, stop, live=True) as reader,
            record_outcome(stop, on_success="segment_ended"),
        ):
            while True:
                try:
                    decoded = reader.read(deadline)
                except SegmentComplete:
                    self.completed = True
                    return
                if decoded is None:  # Only for an explicitly verified natural end.
                    return
                bgr, pts = decoded
                now = self.clock()
                first = start is None
                valid_pts = pts is not None and math.isfinite(pts)
                estimated = not valid_pts
                if first:
                    start = now
                    deadline = start + self.duration_s
                    if valid_pts:
                        origin_pts = pts
                else:
                    # HLS hands the decoder many frames at once. Pace their
                    # presentation; the stream's PTS needn't start at zero.
                    # Use a fixed origin so repeated/missing PTS don't add a
                    # second frame interval when timestamps resume. Re-anchor
                    # discontinuities too large for a continuous live stream.
                    fallback = offset + 1 / reader.info.fps
                    if valid_pts:
                        if origin_pts is None or abs(
                            pts - origin_pts - offset
                        ) > getattr(reader, "timeout", 10):
                            origin_pts = pts - fallback
                            estimated = True
                        relative = pts - origin_pts
                        if relative > offset + 1e-8:
                            offset = relative
                        else:
                            offset = fallback
                            estimated = True
                    else:
                        offset = fallback
                    delay = min(start + offset, deadline) - now
                    if delay > 0 and wait(delay):
                        raise Stopped()
                    now = self.clock()
                    if stop.is_set():
                        raise Stopped()
                    if now >= deadline:
                        self.completed = True
                        return
                wall = self.wall()
                # A late packet is not a longer traffic signal. Sample and
                # debounce in video seconds; live event timestamps remain UTC
                # at processing time, and the deadline stays monotonic.
                yield Frame(
                    bgr,
                    offset,
                    wall,
                    wall,
                    reader.info.fps,
                    first=first,
                    estimated_time=estimated,
                )
