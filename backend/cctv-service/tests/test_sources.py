import itertools
import json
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


@pytest.mark.parametrize("pts_kind", ["stream-clock", "missing", "repeated", "partial"])
def test_live_paces_hls_bursts_before_sampling(pts_kind):
    from src.detector import FrameSampler

    clock = Clock()

    def packets():
        for i in range(300):
            # Two seconds of packets arrive together, e.g. after an HLS segment fetch.
            clock.t = max(clock.t, 2 * (i // 60))
            pts = {
                "stream-clock": 7200 + i / 30,
                "missing": float("nan"),
                "repeated": 0.0,
                "partial": 7200 + (i // 2 * 2) / 30,
            }[pts_kind]
            yield i, pts
        yield SegmentComplete()

    reader = Reader(packets())
    source = LiveSegmentSource(
        "001",
        10,
        reader=lambda *a, **kw: reader,
        clock=clock,
        wall=clock.wall,
        wait=clock.wait,
    )
    frames = list(source.frames(threading.Event()))
    assert len(frames) == 300
    assert all(f.wall_time == f.media_time for f in frames)
    assert frames[-1].elapsed_s == pytest.approx(299 / 30)
    assert clock.t == pytest.approx(299 / 30)
    sampler = FrameSampler(5)
    sampled = [f.bgr for f in frames if sampler.take(f.elapsed_s)]
    assert sampled == list(range(0, 300, 6))


@pytest.mark.parametrize("stop_first", [False, True])
def test_pacing_a_decoded_frame_yields_to_deadline_or_stop(stop_first):
    clock = Clock()
    stop = threading.Event()
    reader = Reader([(1, 20.0), (2, 22.0), None])

    def wait(seconds):
        if stop_first:
            stop.set()
            return True
        return clock.wait(seconds)

    source = LiveSegmentSource(
        "001",
        1,
        reader=lambda *a, **kw: reader,
        clock=clock,
        wall=clock.wall,
        wait=wait,
    )
    frames = source.frames(stop)
    assert next(frames).bgr == 1
    if stop_first:
        with pytest.raises(Stopped):
            next(frames)
        assert not source.completed
    else:
        assert list(frames) == [] and source.completed
        assert clock.t == 1
    assert reader.closed


def test_preflight_rejects_one_frame_short_instead_of_completing_a_missing_green(
    tmp_path, camera
):
    sid = make_clip(tmp_path, seconds=3.8, fps=5, duration_s=4)
    path = labels(tmp_path, [row(green_end_s=4)])
    with pytest.raises(ValueError, match=sid):
        preflight(camera, [sid], tmp_path, path)
    clips = load_playlist(camera, [sid], tmp_path, path)
    with pytest.raises(StreamOpenFailed, match=sid):
        list(ReplaySource(clips).frames(threading.Event(), once=True, realtime=False))


def test_corrupt_final_pts_does_not_extend_last_frame_to_missing_green(
    tmp_path, camera
):
    sid = make_clip(tmp_path, seconds=4)
    path = labels(tmp_path, [row(green_end_s=4)])
    clips = load_playlist(camera, [sid], tmp_path, path)
    reader = Reader([(i, i / 10) for i in range(20)], fps=5, count=20)
    source = ReplaySource(clips, reader=lambda *a: reader)
    with pytest.raises(StreamOpenFailed, match="incomplete green"):
        list(source.frames(threading.Event(), once=True, realtime=False))
    assert reader.closed


def test_live_timestamp_jump_does_not_stall_capture():
    clock = Clock()
    reader = Reader(
        [(i, pts) for i, pts in enumerate([0, 10000, 10000.2, 10000.4])] + [None], fps=5
    )
    source = LiveSegmentSource(
        "001",
        30,
        reader=lambda *a, **kw: reader,
        clock=clock,
        wall=clock.wall,
        wait=clock.wait,
    )
    frames = list(source.frames(threading.Event()))
    assert [f.elapsed_s for f in frames] == pytest.approx([0, 0.2, 0.4, 0.6])
    assert [f.estimated_time for f in frames] == [False, True, False, False]
    assert reader.closed


@pytest.mark.parametrize("clock_error", ["jump", "reset", "missing", "repeat", None])
def test_recording_clock_fallback_cannot_certify_a_signal_period(
    tmp_path, capsys, clock_error
):
    from scripts.check_cctv_signal import main as check_signal
    from scripts.record_cctv_clip import main as record

    clock = Clock()

    def packets():
        for i in range(80):
            image = np.zeros((64, 80, 3), dtype=np.uint8)
            if 20 <= i < 30 or i >= 60:
                image[:10, 60:70, 1] = 255
            pts = 7200 + i / 5
            if i >= 40 and clock_error in ("jump", "reset"):
                pts += 11 if clock_error == "jump" else -7200
            if i == 40 and clock_error == "missing":
                pts = None
            if i == 40 and clock_error == "repeat":
                pts = 7200 + 39 / 5
            yield image, pts
        yield SegmentComplete()

    def source(ccd_id, duration):
        return LiveSegmentSource(
            ccd_id,
            duration,
            reader=lambda *a, **kw: Reader(packets(), fps=5),
            clock=clock,
            wait=clock.wait,
            wall=clock.wall,
        )

    args = ["--camera-id", "T000001", "--ccd-id", "001", "--duration", "16"]
    assert record(args, root=tmp_path, source=source) == 0
    (video,) = tmp_path.rglob("*.mp4")
    meta = json.loads(video.with_suffix(".json").read_text())
    # Live pacing still fills the gap with 0.2 s; only the intact clock can
    # support an 8 s period. For the 11 s jump the real interval was 19 s.
    assert meta["capture_offsets_us"] == [i * 200_000 for i in range(80)]
    capsys.readouterr()
    status = check_signal([str(video), "--roi", "60", "0", "10", "10"])
    output = capsys.readouterr()
    if clock_error:
        assert status == 1 and "P=" not in output.out
        assert "estimated" in output.err
    else:
        assert status == 0 and "P=8.000" in output.out
    assert meta["capture_time_estimated"] is bool(clock_error)


@pytest.mark.parametrize("end", [66, 90])
def test_late_hls_packet_does_not_extend_a_green_flash(camera, end):
    from src.analysis import Analyzer
    from src.detector import Detections

    clock = Clock()

    def packets():
        for i in range(150):
            # A late segment separates adjacent frames by > 1s of wall time.
            if i == 60:
                clock.t = 3
            image = np.zeros((64, 80, 3), dtype=np.uint8)
            if 54 <= i < end:
                image[:10, 60:70, 1] = 255
            yield image, i / 30
        yield SegmentComplete()

    source = LiveSegmentSource(
        "001",
        5,
        reader=lambda *a, **kw: Reader(packets()),
        clock=clock,
        wall=clock.wall,
        wait=clock.wait,
    )
    detector, tracker = Mock(), Mock()
    detector.detect.return_value = Detections([], [])
    tracker.update.return_value = ()
    analyzer = Analyzer(camera, detector=detector, tracker=tracker)
    analyses = [
        a
        for f in source.frames(threading.Event())
        if (a := analyzer.process(f)) is not None
    ]
    completed = [c for a in analyses for c, _ in a.completed]
    # Only the actual 1.2s green qualifies, never the 0.4s flash.
    assert len(completed) == int(end == 90)
    assert len(analyses) == 25
    late = analyses[10].sample.frame
    assert late.elapsed_s == pytest.approx(2)
    assert (
        late.media_time == late.wall_time == datetime(2026, 12, 1, 0, 0, 3, tzinfo=UTC)
    )
