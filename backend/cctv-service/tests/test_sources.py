import itertools
import multiprocessing as mp
import threading
import time
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import numpy as np
import pytest

from src.capture import BoundedReader, SegmentComplete, VideoInfo
from src.dataset import load_playlist
from src.sources import LiveSegmentSource, ReplaySource, preflight
from src.taipei_player import FrameTimeout, Stopped, StreamOpenFailed
from tests.clips import START, labels, make_clip, row


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def wall(self):
        return datetime(2026, 12, 1, tzinfo=UTC) + timedelta(seconds=self.t)

    def wait(self, seconds):
        assert seconds >= 0
        self.t += seconds
        return False


class Reader:
    def __init__(self, items, fps=30, count=4500):
        self.items = iter(items)
        self.info = VideoInfo(fps, 80, 64, count)
        self.closed = False

    def read(self, deadline=None):
        result = next(self.items)
        if isinstance(result, Exception):
            raise result
        return result

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True


def test_replay_real_time_and_loop_notice(tmp_path, camera):
    sid = make_clip(tmp_path, seconds=150, fps=30, video=False)
    (tmp_path / camera.camera_id / f"{sid}.mp4").touch()
    clips = load_playlist(camera, [sid], tmp_path, labels(tmp_path, [row()]))
    clock = Clock()

    def reader(*args, **kwargs):
        return Reader(itertools.chain(((n, n / 30) for n in range(4500)), [None]))

    source = ReplaySource(
        clips, reader=reader, clock=clock, wall=clock.wall, wait=clock.wait
    )
    frames = source.frames(threading.Event())
    start = next(frames)
    *_, end = itertools.islice(frames, 4499)
    restart = next(frames)
    frames.close()
    assert start.first and not end.first and restart.first
    assert (start.loop, restart.loop) == (0, 1)
    assert (restart.wall_time - start.wall_time).total_seconds() == pytest.approx(
        150, rel=0.05
    )
    assert end.media_time == START + timedelta(seconds=4499 / 30)
    assert restart.media_time == START == start.media_time < end.media_time
    assert restart.wall_time.tzinfo is UTC


def test_real_mp4_order_segment_boundary_and_corruption(tmp_path, camera):
    a, b = (
        make_clip(tmp_path, seconds=4),
        make_clip(tmp_path, 90, seconds=4, cycle_length_s=100),
    )
    path = labels(tmp_path, [row(), row(90)])
    clips = preflight(camera, [a, b], tmp_path, path)
    clock = Clock()
    frames = ReplaySource(clips, clock=clock, wall=clock.wall, wait=clock.wait).frames(
        threading.Event()
    )
    data = list(itertools.islice(frames, 41))
    frames.close()
    assert [i for i, f in enumerate(data) if f.first] == [0, 20, 40]
    assert data[19].last and data[20].clip.cycle_length_s == 100
    assert data[20].media_time == START + timedelta(seconds=90)
    assert data[20].loop == 0 and data[40].loop == 1
    assert data[40].wall_time - data[0].wall_time == timedelta(seconds=8)
    clips[0].path.write_bytes(b"broken")
    with pytest.raises(StreamOpenFailed):
        next(ReplaySource(clips).frames(threading.Event()))
    with pytest.raises(ValueError, match=a):
        preflight(camera, [a, b], tmp_path, path)


def test_short_video_never_silently_restarts(tmp_path, camera):
    sid = make_clip(tmp_path, seconds=4, duration_s=10)
    path = labels(tmp_path, [row()])
    with pytest.raises(ValueError, match=sid):
        preflight(camera, [sid], tmp_path, path)
    clips = load_playlist(camera, [sid], tmp_path, path)
    reader = Reader([(1, 0), None], fps=5, count=50)
    with pytest.raises(StreamOpenFailed):
        list(
            ReplaySource(clips, reader=lambda *args, **kwargs: reader).frames(
                threading.Event()
            )
        )
    assert reader.closed


def _hang(conn, target, live):
    if target == "open":
        time.sleep(120)
    conn.send(("opened", VideoInfo(25, 80, 64, 0)))
    conn.recv()
    if target == "mid":
        conn.send(("frame", (1, 0.0)))
        conn.recv()
    time.sleep(120)


@pytest.mark.parametrize(
    "stage,expected",
    [
        ("open", StreamOpenFailed),
        ("first", FrameTimeout),
        ("mid", FrameTimeout),
        ("deadline", SegmentComplete),
        ("stop", Stopped),
    ],
)
def test_hard_bound_on_blocked_decoder(stage, expected):
    before = {p.pid for p in mp.active_children()}
    stop = threading.Event()
    started = time.monotonic()
    with (
        pytest.raises(expected),
        BoundedReader(
            stage,
            stop,
            timeout=0.25,
            open_timeout=0.4 if stage == "open" else 8,
            worker=_hang,
        ) as reader,
    ):
        if stage == "mid":
            assert reader.read() == (1, 0)
        if stage == "stop":
            threading.Timer(0.06, stop.set).start()
        started = time.monotonic()
        reader.read(started + 0.05 if stage == "deadline" else None)
    assert time.monotonic() - started < 2
    assert {p.pid for p in mp.active_children()} <= before


@pytest.mark.parametrize("duration", [0, -1, 151, True, 2.5, "30"])
def test_invalid_live_duration_never_opens_reader(duration):
    factory = Mock(side_effect=AssertionError)
    with pytest.raises(ValueError, match="150"):
        LiveSegmentSource("001", duration, reader=factory)


@pytest.mark.parametrize(
    "finish", [None, StreamOpenFailed(), FrameTimeout(), SegmentComplete()]
)
def test_live_time_and_explicit_end_only(finish):
    clock = Clock()
    reader = Reader([(np.zeros((2, 2, 3)), 0), finish])
    source = LiveSegmentSource(
        "001", 3, reader=lambda *a, **kw: reader, clock=clock, wall=clock.wall
    )
    stream = source.frames(threading.Event())
    f = next(stream)
    assert f.first and f.wall_time == f.media_time and f.elapsed_s == 0
    if isinstance(finish, (StreamOpenFailed, FrameTimeout)):
        with pytest.raises(type(finish)):
            next(stream)
    else:
        assert list(stream) == []
        assert source.completed is isinstance(finish, SegmentComplete)
    assert reader.closed
