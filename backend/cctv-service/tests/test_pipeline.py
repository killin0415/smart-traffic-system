import threading
from datetime import timedelta
from unittest.mock import Mock

import numpy as np
import pytest

from src.analysis import Analyzer
from src.dataset import Clip, Label
from src.detector import Detections
from src.pipeline import CameraWorker, Conflict
from src.sources import Frame
from src.taipei_player import RateLimited
from src.tracker import Track
from tests.clips import START, row, session


class Sink:
    def __init__(self):
        self.events = []
        self.ready = threading.Event()

    def publish(self, event):
        self.events.append(event)
        self.ready.set()


class Source:
    def __init__(self, frames=(), error=None, wait=True):
        self.data = frames
        self.error = error
        self.wait = wait
        self.started = threading.Event()
        self.closed = threading.Event()

    def frames(self, stop):
        self.stop = stop
        self.started.set()
        try:
            if self.error:
                raise self.error
            yield from self.data
            if self.wait:
                stop.wait(5)
        finally:
            self.closed.set()


def clip(camera, offset=0):
    return Clip(
        None,
        camera,
        session(offset),
        START + timedelta(seconds=offset),
        4,
        5,
        80,
        64,
        90,
        (Label(**row(offset)),),
    )


def segment(camera, offset=0, loop=0):
    item = clip(camera, offset)
    for t in (0, 1, 3, 3.5):
        wall = START + timedelta(days=1, seconds=offset + 180 * loop + t)
        image = np.full((64, 80, 3), int(t * 30), dtype=np.uint8)
        yield Frame(
            image,
            t,
            wall,
            item.started_at + timedelta(seconds=t),
            5,
            item,
            loop,
            t == 0,
            t == 3.5,
        )


def fake_analysis(camera):
    detector = Mock()
    detector.detect.return_value = Detections([([8, 8, 10, 10], 0.9, "car")], [])
    tracker = Mock()
    tracker.update.return_value = (Track("1", (8, 8, 18, 18), "car"),)
    return Analyzer(camera, detector=detector, tracker=tracker)


@pytest.fixture
def harness(camera, monkeypatch):
    sink = Sink()
    model = Mock(model_loaded=True)
    model.predict.return_value = True
    analyzer = fake_analysis(camera)
    worker = CameraWorker(
        camera, model, publisher=sink, analyzer_factory=lambda c: analyzer
    )
    replay = Mock()
    live = Mock()
    monkeypatch.setattr("src.pipeline.ReplaySource", replay)
    monkeypatch.setattr("src.pipeline.LiveSegmentSource", live)
    monkeypatch.setattr("src.pipeline.preflight", lambda c, ids, *args: [clip(c)])
    yield worker, sink, replay, live, analyzer
    worker.stop()


def test_reset_track_ids_continue_across_clips_but_not_loop(harness, camera):
    worker, sink, replay, _, analysis = harness
    source = Source([*segment(camera), *segment(camera, 90), *segment(camera, 0, 1)])
    replay.return_value = source
    published = threading.Event()
    original = sink.publish

    def publish(event):
        if event["state"] != "offline":
            assert worker.snapshots.get(event["observed_at"])
        original(event)
        if len(sink.events) == 3:
            published.set()

    sink.publish = publish
    worker.replay([session()])
    assert published.wait(2)
    assert [e["state"] for e in sink.events] == ["queued", "congested", "queued"]
    assert [len(e["cycles"]) for e in sink.events] == [1, 2, 1]
    assert analysis.tracker.reset.call_count == 2
    worker.stop()
    worker.stop()
    assert source.closed.is_set()
    assert len(sink.events) == 4 and sink.events[-1]["reason"] == "stopped"
    assert not worker.snapshots.get()


def test_replay_to_replay_to_failed_live_does_not_auto_resume(harness, camera):
    worker, sink, replay, live, _ = harness
    first = Source(segment(camera))
    other = Source()
    replay.side_effect = [first, other]
    worker.replay([session()])
    assert sink.ready.wait(2)
    stamp = sink.events[0]["observed_at"]
    worker.replay([session(90)])
    assert first.closed.is_set() and other.started.wait(2)
    assert worker.status()["observed_at"] is None
    assert (
        worker.snapshots.get(stamp) is None and sink.events[-1]["reason"] == "stopped"
    )
    live.return_value = Source(error=RateLimited())
    worker.live(2)
    assert worker.idle.wait(2)
    assert [e["reason"] for e in sink.events] == [
        None,
        "stopped",
        "stopped",
        "rate_limited",
    ]
    assert sink.events[-1]["source"] == "live"
    assert worker.status()["last_reason"] == "rate_limited"
    assert other.closed.is_set() and worker.status()["source"] == "idle"


def test_stop_discards_in_flight_prediction_and_waits_for_offline(harness, camera):
    worker, sink, replay, *_ = harness
    source = Source(segment(camera))
    replay.return_value = source
    reached, release = threading.Event(), threading.Event()

    def classify(_):
        reached.set()
        assert release.wait(3)
        return True

    worker.classifier.predict.side_effect = classify
    worker.replay([session()])
    assert reached.wait(2)
    stopper = threading.Thread(target=worker.stop)
    stopper.start()
    assert source.stop.wait(2)
    assert stopper.is_alive()
    release.set()
    stopper.join(2)
    assert not stopper.is_alive()
    assert source.closed.is_set()
    assert [e["state"] for e in sink.events] == ["offline"]
    assert worker.snapshots.get() is None


def test_already_committed_publish_precedes_offline_and_ack(harness, camera):
    worker, sink, replay, *_ = harness
    source = Source(segment(camera))
    replay.return_value = source
    sent, release, offline, finish = (threading.Event() for _ in range(4))

    def publish(event):
        sink.events.append(event)
        if event["state"] == "offline":
            assert source.closed.is_set() and worker.snapshots.get() is None
            offline.set()
            assert finish.wait(3)
        else:
            sent.set()
            assert release.wait(3)

    sink.publish = publish
    worker.replay([session()])
    assert sent.wait(2)
    stopper = threading.Thread(target=worker.stop)
    stopper.start()
    assert source.stop.wait(2)
    release.set()
    assert offline.wait(2) and stopper.is_alive()
    finish.set()
    stopper.join(2)
    assert not stopper.is_alive()
    assert [e["state"] for e in sink.events] == ["queued", "offline"]
    assert sink.events[1]["observed_at"] > sink.events[0]["observed_at"]


def test_natural_end_wins_stop_race(harness):
    worker, sink, _, live, _ = harness
    live.return_value = Source(wait=False)
    allow = threading.Event()
    original = sink.publish

    def publish(event):
        original(event)
        allow.wait(3)

    sink.publish = publish
    worker.live(1)
    assert sink.ready.wait(2)
    stopper = threading.Thread(target=worker.stop)
    stopper.start()
    allow.set()
    stopper.join(2)
    assert len(sink.events) == 1 and sink.events[0]["reason"] == "segment_ended"


def test_only_one_live_request_wins(harness):
    worker, sink, _, live, _ = harness
    live.return_value = Source()
    worker.live(2)
    with pytest.raises(Conflict):
        worker.live(2)
    with pytest.raises(Conflict):
        worker.replay([session()])
    assert not sink.events


@pytest.mark.parametrize(
    "case", ["segment_ended", "frame_timeout", "stream_open_failed"]
)
def test_source_conclusion_precedes_stop_even_during_decoder_cleanup(harness, case):
    from src.capture import SegmentComplete, VideoInfo
    from src.sources import LiveSegmentSource
    from src.taipei_player import FrameTimeout, StreamOpenFailed

    worker, sink, _, live, _ = harness
    cleaning, release = threading.Event(), threading.Event()

    class SlowClose:
        info = VideoInfo(5, 80, 64, 0)

        def __enter__(self):
            return self

        def read(self, deadline):
            if deadline is None:
                return np.zeros((64, 80, 3), dtype=np.uint8), 0.0
            raise {
                "segment_ended": SegmentComplete,
                "frame_timeout": FrameTimeout,
                "stream_open_failed": StreamOpenFailed,
            }[case]()

        def __exit__(self, *args):
            cleaning.set()
            assert release.wait(4)

    live.return_value = LiveSegmentSource("001", 3, reader=lambda *a, **kw: SlowClose())
    worker.live(3)
    assert cleaning.wait(2)
    stopper = threading.Thread(target=worker.stop)
    stopper.start()
    try:
        assert worker.current.cancel.wait(2)
        assert stopper.is_alive()
    finally:
        release.set()
        stopper.join(2)
    assert [e["reason"] for e in sink.events] == [case]
    assert worker.status()["last_reason"] == case
