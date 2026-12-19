import threading
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from main import create_app
from src.pipeline import CameraWorker
from src.sources import Frame
from src.taipei_player import FrameTimeout
from tests.clips import labels, make_clip, row, session
from tests.test_pipeline import Sink, Source, fake_analysis, segment

URL = "/cameras/T000123"


@pytest.fixture
def api(config_file, tmp_path, monkeypatch, camera):
    monkeypatch.setenv("CCTV_MODE", "idle")
    sink = Sink()
    make_clip(tmp_path)
    make_clip(tmp_path, 90)
    make_clip(tmp_path, 180)
    path = labels(tmp_path, [row(), row(90)])

    def worker(*args, **kwargs):
        return CameraWorker(
            *args, **kwargs, publisher=sink, analyzer_factory=fake_analysis
        )

    app = create_app(
        cameras_path=config_file,
        classifier=Mock(model_loaded=True),
        root=tmp_path,
        labels_path=path,
        worker_factory=worker,
    )
    replay, live = Mock(), Mock()
    monkeypatch.setattr("src.pipeline.ReplaySource", replay)
    monkeypatch.setattr("src.pipeline.LiveSegmentSource", live)
    with TestClient(app) as client:
        yield client, sink, replay, live, app.state.workers[camera.camera_id]


def test_unknown_and_idle_endpoints(api):
    client, sink, *_ = api
    assert client.get("/health").json() == {
        "status": "healthy",
        "service": "cctv-service",
        "model_loaded": True,
        "cameras": 1,
    }
    assert client.get("/cameras").json() == [
        {
            "camera_id": "T000123",
            "state": "offline",
            "source": "idle",
            "session_id": None,
            "last_reason": None,
            "observed_at": None,
            "consecutive_uncleared": 0,
        }
    ]
    for camera in [URL, "/cameras/unknown"]:
        assert client.get(camera + "/snapshot.jpg").status_code == 404
    for name, payload in [
        ("replay", {"session_ids": [session()]}),
        ("live-segment", {"duration_s": 5}),
        ("stop", {}),
    ]:
        assert client.post("/cameras/unknown/" + name, json=payload).status_code == 404
    assert client.post(URL + "/stop").status_code == 200
    assert not sink.events


def test_replay_snapshot_reject_bad_switch_stop_and_old_snapshot(api, camera, tmp_path):
    client, sink, replay, _, worker = api
    first = Source(segment(camera))
    second = Source(segment(camera, 90))
    replay.side_effect = [first, second]

    def switch(ids):
        return client.post(URL + "/replay", json={"session_ids": ids})

    assert switch([session()]).status_code == 200
    assert sink.ready.wait(2)
    stamp = sink.events[0]["observed_at"]
    assert client.get("/cameras").json()[0]["session_id"] == session()
    url = URL + "/snapshot.jpg"

    def still(stamp):
        return client.get(url, params={"observedAt": stamp})

    decision = still(stamp)
    assert (
        decision.status_code == 200 and decision.headers["content-type"] == "image/jpeg"
    )
    assert decision.headers["cache-control"] == "no-store"
    assert decision.content.startswith(b"\xff\xd8")
    assert client.get(url).status_code == 200
    assert still("old").status_code == 404 and still("").status_code == 404
    for bad in [[], ["../x"], [12], ["20261232T250000"]]:
        assert switch(bad).status_code == 422
    for n, code in [(180, 409), (270, 404)]:
        response = switch([session(n)])
        assert response.status_code == code and session(n) in response.text
    make_clip(tmp_path, 90, started_at="2026-11-01T09:01:30+08:00")
    mismatch = switch([session(90)])
    assert mismatch.status_code == 409 and session(90) in mismatch.text
    assert "started_at" in mismatch.text and not first.closed.is_set()
    make_clip(tmp_path, 90)
    assert still(stamp).content == decision.content and len(sink.events) == 1
    assert switch([session(90)]).status_code == 200
    assert first.closed.is_set()
    assert still(stamp).status_code == 404
    assert client.post(URL + "/stop").status_code == 200
    assert worker.idle.is_set() and client.get(url).status_code == 404
    assert client.post(URL + "/stop").status_code == 200
    assert [e["reason"] for e in sink.events if e["reason"]] == ["stopped", "stopped"]


def test_live_duration_roi_model_and_conflicts(api):
    client, sink, _, live, worker = api

    def start(duration):
        return client.post(URL + "/live-segment", json={"duration_s": duration})

    def replay():
        return client.post(URL + "/replay", json={"session_ids": [session()]})

    for invalid in [0, 151, True, "10", 10.0, None]:
        assert start(invalid).status_code == 422
    assert not live.called
    worker.classifier.model_loaded = False
    assert start(1).status_code == replay().status_code == 503
    worker.classifier.model_loaded = True
    worker.camera.signal_roi = None
    assert start(1).status_code == 409
    worker.camera.signal_roi = [0, 0, 10, 10]
    assert not sink.events
    live.return_value = Source()
    response = start(150)
    assert response.status_code == 202 and response.json()["source"] == "live"
    assert live.return_value.started.wait(1)
    assert start(2).status_code == replay().status_code == 409
    assert client.post(URL + "/stop").status_code == 200
    assert len(sink.events) == 1 and sink.events[0]["source"] == "live"
    live.return_value = Source(error=FrameTimeout())
    assert start(1).status_code == 202
    assert worker.idle.wait(2)
    state = client.get("/cameras").json()[0]
    assert state["source"] == "idle" and state["last_reason"] == "frame_timeout"
    assert state["observed_at"] == sink.events[-1]["observed_at"]


def test_live_accepted_during_open_and_while_streaming_and_stop_waits_for_offline(
    api, camera
):
    client, sink, _, live, worker = api
    started, show, finish = (threading.Event() for _ in range(3))

    def frames(stop):
        started.set()
        show.wait(3)
        f = next(segment(camera))
        yield Frame(f.bgr, 0, f.wall_time, f.wall_time, 5, first=True)
        stop.wait(3)

    live.return_value.frames = frames

    def start():
        return client.post(URL + "/live-segment", json={"duration_s": 5})

    assert start().status_code == 202 and started.wait(1)
    assert start().status_code == 409
    show.set()
    for _ in range(80):
        if client.get(URL + "/snapshot.jpg").status_code == 200:
            break
        finish.wait(0.01)
    else:
        pytest.fail("worker never displayed its first processed frame")
    assert start().status_code == 409
    assert (
        client.post(URL + "/replay", json={"session_ids": [session()]}).status_code
        == 409
    )
    publish = sink.publish

    def blocking(event):
        publish(event)
        finish.wait(3)

    sink.publish = blocking
    response = []
    t = threading.Thread(target=lambda: response.append(client.post(URL + "/stop")))
    t.start()
    assert sink.ready.wait(2) and not response
    finish.set()
    t.join(2)
    assert response[0].status_code == 200 and worker.idle.is_set()
