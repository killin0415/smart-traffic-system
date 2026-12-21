import json
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

import main
from src.pipeline import CameraWorker
from tests.clips import labels, make_clip, row, session
from tests.test_pipeline import Sink, Source, fake_analysis


def test_health_without_a_model_or_cameras(tmp_path):
    assert "cctv-service" in main.app.title
    file = tmp_path / "empty.json"
    file.write_text("[]")
    with TestClient(
        main.create_app(cameras_path=file, model_path=tmp_path / "absent")
    ) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {
            "service": "cctv-service",
            "status": "healthy",
            "model_loaded": False,
            "cameras": 0,
        }


def test_invalid_configuration_refuses_startup(config_file):
    config_file.write_text('[{"camera_id":"bad"}]')
    with (
        pytest.raises(ValueError, match="bad.*ccd_id"),
        TestClient(main.create_app(cameras_path=config_file)),
    ):
        pytest.fail("bad camera was accepted")


@pytest.mark.parametrize("mode,loaded", [("idle", True), ("replay", False)])
def test_idle_mode_and_missing_model_do_not_start_workers(
    tmp_path, config_file, camera_data, mode, loaded, monkeypatch
):
    monkeypatch.setenv("CCTV_MODE", mode)
    camera_data["replay_clips"] = [session()]
    config_file.write_text(json.dumps([camera_data]))
    monkeypatch.setattr("src.pipeline.preflight", Mock(side_effect=AssertionError))
    classifier = Mock(model_loaded=True) if loaded else None
    app = main.create_app(
        cameras_path=config_file, model_path=tmp_path / "absent", classifier=classifier
    )
    with TestClient(app) as client:
        assert client.get("/health").json()["model_loaded"] is loaded
        assert client.get("/cameras").json()[0]["source"] == "idle"
        if not loaded:
            for action, body in [
                ("replay", {"session_ids": [session()]}),
                ("live-segment", {"duration_s": 2}),
            ]:
                assert (
                    client.post("/cameras/T000123/" + action, json=body).status_code
                    == 503
                )


def test_autostart_with_bridge_and_bad_playlists_are_independent(
    tmp_path, config_file, camera_data, monkeypatch, caplog
):
    monkeypatch.delenv("CCTV_MODE", raising=False)
    cameras = []
    for i, name in enumerate(["good", "unlabelled", "empty", "missing"]):
        sid = make_clip(tmp_path, camera=name, no_valid_cycle=name == "empty")
        cameras.append({**camera_data, "camera_id": name, "replay_clips": [sid]})
    cameras[0]["replay_clips"].insert(
        0, make_clip(tmp_path, -8, camera="good", no_valid_cycle=True)
    )
    cameras[-1]["replay_clips"] = [session(999)]
    config_file.write_text(json.dumps(cameras))
    path = labels(tmp_path, [row(camera_id="good")])
    monkeypatch.setattr("src.pipeline.ReplaySource", lambda clips: Source())
    sink = Sink()

    def worker(*args, **kwargs):
        return CameraWorker(
            *args, **kwargs, publisher=sink, analyzer_factory=fake_analysis
        )

    app = main.create_app(
        cameras_path=config_file,
        classifier=Mock(model_loaded=True),
        root=tmp_path,
        labels_path=path,
        worker_factory=worker,
    )
    with TestClient(app) as client:
        assert [c["source"] for c in client.get("/cameras").json()] == [
            "replay",
            "idle",
            "idle",
            "idle",
        ]
        assert all(name in caplog.text for name in ("unlabelled", "empty", "missing"))
        assert not sink.events
    assert len(sink.events) == 1 and sink.events[0]["reason"] == "stopped"
