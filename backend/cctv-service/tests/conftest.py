import json

import pytest


@pytest.fixture
def camera_data():
    return {
        "camera_id": "T000123",
        "ccd_id": "001",
        "name": "測試路口",
        "intersection": {"lat": 25.03, "lng": 121.51},
        "approach_bearing_deg": 90,
        "cycle_length_s": 90,
        "lane_polygon": [[0, 0], [50, 0], [50, 60], [0, 60]],
        "stop_line": [[0, 40], [50, 40]],
        "upstream_side_point": [25, 15],
        "signal_roi": [60, 0, 10, 10],
        "replay_clips": [],
    }


@pytest.fixture
def camera(camera_data):
    from src.config import Camera

    return Camera.model_validate(camera_data)


@pytest.fixture
def config_file(tmp_path, camera_data):
    path = tmp_path / "cameras.json"
    path.write_text(json.dumps([camera_data]), encoding="utf-8")
    return path
