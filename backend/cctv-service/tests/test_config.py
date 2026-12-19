import json

import pytest

from src.config import load_cameras


def test_valid_config_can_omit_live_support(config_file, camera_data):
    camera_data.update(signal_roi=None, replay_clips=["20261220T123456"])
    config_file.write_text(json.dumps([camera_data]), encoding="utf-8")
    (camera,) = load_cameras(config_file)
    assert camera.camera_id == "T000123"
    assert camera.ccd_id == "001"
    assert camera.intersection.lat == 25.03
    assert camera.signal_roi is None


@pytest.mark.parametrize(
    "field",
    [
        "camera_id",
        "ccd_id",
        "name",
        "intersection",
        "approach_bearing_deg",
        "cycle_length_s",
        "lane_polygon",
        "stop_line",
        "upstream_side_point",
        "signal_roi",
        "replay_clips",
    ],
)
def test_required_fields(config_file, camera_data, field):
    del camera_data[field]
    config_file.write_text(json.dumps([camera_data]), encoding="utf-8")
    with pytest.raises(
        ValueError, match=rf"{camera_data.get('camera_id', '1')}.*{field}"
    ):
        load_cameras(config_file)


@pytest.mark.parametrize(
    "field,value",
    [
        *(
            ("camera_id", v)
            for v in ("", ".", "..", "a b", "a/", "a\\x", "a?", "%20", "#", "\n")
        ),
        ("name", "  "),
        ("ccd_id", ""),
        ("cycle_length_s", 0),
        ("cycle_length_s", True),
        ("cycle_length_s", float("inf")),
        ("approach_bearing_deg", -1),
        ("approach_bearing_deg", 360),
        ("intersection", {"lat": -92, "lng": 120}),
        ("lane_polygon", [[0, 0], [0, 2]]),
        ("stop_line", [[0, 0]]),
        ("stop_line", [[1, 1], [1, 1]]),
        ("upstream_side_point", [20, 40]),
        ("signal_roi", [0, 0, 0, 2]),
        ("replay_clips", ["../../secret"]),
        ("replay_clips", ["20260332T250000"]),
    ],
)
def test_invalid_config(config_file, camera_data, field, value):
    config_file.write_text(
        json.dumps([{**camera_data, field: value}]), encoding="utf-8"
    )
    with pytest.raises(ValueError) as caught:
        load_cameras(config_file)
    assert field in str(caught.value)
    if field != "camera_id":
        assert "T000123" in str(caught.value)


def test_duplicate_id(config_file, camera_data):
    config_file.write_text(json.dumps([camera_data] * 2), encoding="utf-8")
    with pytest.raises(ValueError, match="T000123.*camera_id"):
        load_cameras(config_file)
