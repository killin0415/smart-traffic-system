import json
from datetime import UTC, datetime
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from scripts.record_cctv_clip import main
from src.sources import Frame
from src.taipei_player import (
    CameraNotResponding,
    FrameTimeout,
    PollTimeout,
    RateLimited,
    StreamOpenFailed,
)

BASE = ["--camera-id", "T000123", "--ccd-id", "001", "--duration"]


@pytest.mark.parametrize("invalid", ["0", "1.5", "-4", "151", "x"])
def test_invalid_duration_before_network(tmp_path, invalid, capsys):
    with pytest.raises(SystemExit) as exc:
        main(BASE + [invalid], root=tmp_path, source=Mock(side_effect=AssertionError))
    assert exc.value.code != 0 and "150" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "failure",
    [
        CameraNotResponding("cancel"),
        RateLimited(),
        PollTimeout(),
        StreamOpenFailed(),
        FrameTimeout(),
    ],
)
def test_no_first_frame_leaves_no_artifacts(tmp_path, failure, capsys):
    source = Mock()
    source.return_value.frames.side_effect = failure
    assert main(BASE + ["5"], root=tmp_path, source=source) == 1
    assert str(failure) in capsys.readouterr().err
    assert not list(tmp_path.rglob("*"))


@pytest.mark.parametrize(
    "failure", [None, StreamOpenFailed(), FrameTimeout(), "early_end"]
)
def test_one_mp4_sidecar_and_partial_failure(tmp_path, failure, capsys):
    def stream(_):
        for i in range(10 if failure is None else 4):
            ts = datetime(2026, 12, 1, 1, 2, 3, i * 100000, UTC)
            yield Frame(
                np.zeros((64, 80, 3), dtype=np.uint8), i / 10, ts, ts, 10, first=not i
            )
        if isinstance(failure, Exception):
            raise failure

    factory = Mock()
    factory.return_value.frames = stream
    factory.return_value.completed = failure is None
    assert main(BASE + ["1"], root=tmp_path, source=factory) == int(failure is not None)
    assert factory.call_count == 1
    (path,) = tmp_path.rglob("*.mp4")
    meta = json.loads(path.with_suffix(".json").read_text())
    assert path.parent.name == meta["camera_id"] == "T000123"
    assert meta["ccd_id"] == "001" and meta["session_id"] == path.stem
    ts = datetime.fromisoformat(meta["started_at"])
    assert ts.utcoffset() is not None and ts.strftime("%Y%m%dT%H%M%S") == path.stem
    assert meta["truncated"] is (failure is not None)
    assert (meta["width"], meta["height"], meta["fps"]) == (80, 64, 10)
    assert meta["duration_s"] == pytest.approx(0.4 if failure else 1)
    assert meta["capture_offsets_us"] == [
        i * 100_000 for i in range(4 if failure else 10)
    ]
    assert meta["capture_time_estimated"] is False
    if failure:
        assert meta["reason"] == (
            "frame_timeout"
            if isinstance(failure, FrameTimeout)
            else "stream_open_failed"
        )
        assert meta["reason"] in capsys.readouterr().err
    cap = cv2.VideoCapture(str(path))
    assert cap.isOpened() and cap.get(cv2.CAP_PROP_FRAME_COUNT) == (
        4 if failure else 10
    )
    cap.release()


def test_record_retains_source_offsets_instead_of_synthesizing_uniform_time(tmp_path):
    def stream(_):
        for i, offset in enumerate((0.0, 0.033333, 1.25, 1.406)):
            # Wall time is deliberately the same for all frames delivered in a burst.
            ts = datetime(2026, 12, 1, 1, 2, 3, tzinfo=UTC)
            yield Frame(
                np.zeros((64, 80, 3), dtype=np.uint8), offset, ts, ts, 10, first=not i
            )

    factory = Mock()
    factory.return_value.frames = stream
    factory.return_value.completed = True
    assert main(BASE + ["2"], root=tmp_path, source=factory) == 0
    (path,) = tmp_path.rglob("*.json")
    meta = json.loads(path.read_text())
    assert meta["capture_offsets_us"] == [0, 33_333, 1_250_000, 1_406_000]
    assert meta["duration_s"] == pytest.approx(0.4)  # actual MP4 duration


def test_capture_offsets_only_cover_frames_that_fit_the_mp4(tmp_path):
    def stream(_):
        ts = datetime(2026, 12, 1, 1, 2, 3, tzinfo=UTC)
        for i in range(6):
            yield Frame(
                np.zeros((64, 80, 3), dtype=np.uint8),
                i / 6,
                ts,
                ts,
                5,
                first=not i,
                estimated_time=i == 5,
            )

    factory = Mock()
    factory.return_value.frames = stream
    factory.return_value.completed = True
    assert main(BASE + ["1"], root=tmp_path, source=factory) == 0
    (path,) = tmp_path.rglob("*.json")
    meta = json.loads(path.read_text())
    assert meta["capture_offsets_us"] == [0, 166_667, 333_333, 500_000, 666_667]
    assert meta["capture_time_estimated"] is False  # last input frame not written
    assert meta["duration_s"] == 1
    cap = cv2.VideoCapture(str(path.with_suffix(".mp4")))
    try:
        assert cap.get(cv2.CAP_PROP_FRAME_COUNT) == len(meta["capture_offsets_us"])
    finally:
        cap.release()


def test_duration_is_capped_when_requested_length_ends_between_frames(tmp_path):
    def stream(_):
        ts = datetime(2026, 12, 1, 1, 2, 3, tzinfo=UTC)
        for i in range(26):
            yield Frame(
                np.zeros((64, 80, 3), dtype=np.uint8), i / 8.5, ts, ts, 8.5, first=not i
            )

    factory = Mock()
    factory.return_value.frames = stream
    factory.return_value.completed = True
    assert main(BASE + ["3"], root=tmp_path, source=factory) == 0
    (path,) = tmp_path.rglob("*.json")
    meta = json.loads(path.read_text())
    assert len(meta["capture_offsets_us"]) == 26  # round(8.5 * 3)
    assert meta["duration_s"] == 3
    assert len(meta["capture_offsets_us"]) - meta["duration_s"] * meta["fps"] == 0.5
