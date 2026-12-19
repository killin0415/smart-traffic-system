"""Supervise native OpenCV calls outside the worker.

VideoCapture.release() from a second thread is not a cancellation primitive.
One child owns the handle, reads only on demand and can be terminated even
when FFmpeg is stuck in open/read. No decoder outlives the source.
"""

import logging
import math
import multiprocessing
import threading
import time
from contextlib import contextmanager
from typing import NamedTuple

from src.config import positive_env
from src.taipei_player import (
    FrameTimeout,
    SourceError,
    Stopped,
    StreamOpenFailed,
    stream_url,
)


class VideoInfo(NamedTuple):
    fps: float
    width: int
    height: int
    count: int


class SegmentComplete(Exception):
    """The requested monotonic deadline, not a decoder error, ended live capture."""


class SourceControl(threading.Event):
    """The first terminal cause wins, independently of how long teardown takes."""

    def __init__(self):
        super().__init__()
        self._reason = None
        self._guard = threading.Lock()

    def claim(self, reason: str) -> str:
        with self._guard:
            if self._reason is None:
                self._reason = reason
            return self._reason


@contextmanager
def record_outcome(stop, on_success=None):
    """Leave this scope *before* closing the reader, including on open failure.

    Recording and offline tools use a plain Event: only a service worker has
    a competing stop command and a final Kafka reason to arbitrate.
    """
    try:
        yield
    except SourceError as exc:
        if isinstance(stop, SourceControl):
            stop.claim(exc.reason)
        raise
    else:
        if on_success and isinstance(stop, SourceControl):
            stop.claim(on_success)


def _decode(conn, target, live):
    import cv2

    cap = None
    try:
        if live:
            logging.basicConfig(level=logging.INFO)
            target = stream_url(target)
            conn.send(("opening", None))
        cap = cv2.VideoCapture(str(target), cv2.CAP_FFMPEG)
        if not cap.isOpened():
            raise StreamOpenFailed("decoder open failed")
        fps = cap.get(cv2.CAP_PROP_FPS)
        if not math.isfinite(fps) or fps <= 0:
            raise StreamOpenFailed("invalid frame rate")
        info = VideoInfo(
            fps,
            int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
            int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            0 if live else int(cap.get(cv2.CAP_PROP_FRAME_COUNT)),
        )
        conn.send(("opened", info))
        count = 0
        while conn.recv():
            ok, frame = cap.read()
            if not ok:
                if not live and count == info.count and count > 0:
                    conn.send(("frame", None))
                    return
                raise StreamOpenFailed("decoder read failed")
            pts = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
            count += 1
            conn.send(("frame", (frame, pts)))
    except (EOFError, BrokenPipeError):
        pass
    except SourceError as exc:
        conn.send(("error", exc))
    except Exception as exc:  # noqa: BLE001 - child boundary; never send URLs or native errors
        conn.send(("error", StreamOpenFailed(type(exc).__name__)))
    finally:
        if cap is not None:
            cap.release()
        conn.close()


class BoundedReader:
    def __init__(
        self,
        target,
        stop,
        *,
        live=False,
        timeout=None,
        open_timeout=10,
        worker=_decode,
        clock=time.monotonic,
    ):
        self.stop = stop
        self.timeout = timeout or positive_env("CCTV_FRAME_TIMEOUT_S", 10)
        self.open_timeout = open_timeout
        self.clock = clock
        self.live = live
        context = multiprocessing.get_context("spawn")
        self.conn, self.child = context.Pipe()
        self.process = context.Process(
            target=worker, args=(self.child, target, live), daemon=True
        )

    def _receive(self, deadline, error):
        while True:
            if self.stop.is_set():
                raise Stopped()
            remaining = deadline - self.clock()
            if remaining <= 0:
                raise error()
            if self.conn.poll(min(remaining, 0.05)):
                try:
                    kind, result = self.conn.recv()
                except (EOFError, OSError) as exc:
                    raise StreamOpenFailed("decoder exited") from exc
                if self.stop.is_set():
                    raise Stopped()
                if self.clock() >= deadline:
                    raise error()
                if kind == "error":
                    raise result
                return kind, result

    def __enter__(self):
        if self.stop.is_set():
            self.child.close()
            self.conn.close()
            raise Stopped()
        self.process.start()
        self.child.close()
        try:
            with record_outcome(self.stop):
                if self.live:
                    # Bound the entire player handshake, including DNS and trickling bodies.
                    self._receive(self.clock() + 120, StreamOpenFailed)
                _, self.info = self._receive(
                    self.clock() + self.open_timeout, StreamOpenFailed
                )
            self.last_frame = self.clock()
            return self
        except BaseException:
            self.close()
            raise

    def read(self, deadline=None):
        limit = self.last_frame + self.timeout
        error = FrameTimeout
        if deadline is not None and deadline <= limit:
            limit, error = deadline, SegmentComplete
        if self.stop.is_set():
            raise Stopped()
        if self.clock() >= limit:
            raise error()
        try:
            self.conn.send(True)
        except OSError as exc:
            raise StreamOpenFailed("decoder closed") from exc
        _, decoded = self._receive(limit, error)
        self.last_frame = self.clock()
        return decoded

    def close(self):
        # Closing the parent pipe normally lets the decoder release cleanly.
        self.conn.close()
        self.process.join(0.1)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(1)
        if self.process.is_alive():
            self.process.kill()
            self.process.join()
        self.process.close()

    def __exit__(self, *args):
        self.close()
