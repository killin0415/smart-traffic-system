import json

import cv2
import numpy as np
import pytest

from scripts.check_cctv_signal import main


def signal_clip(tmp_path):
    """Initial partial green; two measurable starts; last green cut off."""
    path = tmp_path / "timing.mp4"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 5, (80, 64))
    assert writer.isOpened()
    try:
        for i in range(80):
            t = i / 5
            frame = np.zeros((64, 80, 3), np.uint8)
            if t < 2 or 4 <= t < 6 or 8 <= t < 8.4 or t >= 12:
                frame[:10, 60:70] = (0, 255, 0)
            writer.write(frame)
    finally:
        writer.release()
    return path


def test_timing_is_read_only_and_distinguishes_partial_green(tmp_path, capsys):
    video = signal_clip(tmp_path)
    assert (
        main([str(video), "--roi", "60", "0", "10", "10", "--cycle-length-s", "8"]) == 0
    )
    out = capsys.readouterr().out
    assert "4.000" in out and "6.000" in out and "12.000" in out
    assert "P=8.000" in out and "within" in out and "incomplete" in out
    assert sorted(tmp_path.iterdir()) == [video]


def test_calibration_uses_capture_time_not_compressed_video_or_wall_time(
    tmp_path, capsys
):
    video = signal_clip(tmp_path)
    sidecar = video.with_suffix(".json")
    data = json.dumps(
        {
            "session_id": video.stem,
            "capture_offsets_us": [250_000 * i for i in range(80)],
        }
    )
    sidecar.write_text(data, encoding="utf-8")
    assert (
        main([str(video), "--roi", "60", "0", "10", "10", "--cycle-length-s", "12"])
        == 0
    )
    out = capsys.readouterr().out
    assert "capture" in out and "5.000" in out and "15.000" in out
    assert "clock repairs" in out  # older recordings lack the PTS fallback marker
    assert "P=10.000" in out and "P=8.000" not in out
    assert sidecar.read_text(encoding="utf-8") == data


def test_one_second_gap_must_not_be_interpreted_as_a_continuous_signal(
    tmp_path, capsys
):
    video = signal_clip(tmp_path)
    offsets = [i * 200_000 + (800_000 if i >= 40 else 0) for i in range(80)]
    video.with_suffix(".json").write_text(
        json.dumps({"session_id": video.stem, "capture_offsets_us": offsets}),
        encoding="utf-8",
    )
    assert main([str(video), "--roi", "60", "0", "10", "10"]) == 1
    output = capsys.readouterr()
    assert "gap" in output.err and "P=" not in output.out


@pytest.mark.parametrize(
    "offsets",
    [
        None,
        [0],
        [0] * 80,
        list(range(1, 81)),
        [False, *range(1, 80)],
        [0, 1.0, *range(2, 80)],
        [0, 2, 1, *range(3, 80)],
        [*range(79), 150_000_001],
    ],
)
def test_invalid_trace_never_falls_back_to_nominal_fps(tmp_path, capsys, offsets):
    video = signal_clip(tmp_path)
    video.with_suffix(".json").write_text(
        json.dumps({"session_id": video.stem, "capture_offsets_us": offsets}),
        encoding="utf-8",
    )
    assert main([str(video), "--roi", "60", "0", "10", "10"]) == 1
    output = capsys.readouterr()
    assert "capture_offsets_us" in output.err and "P=" not in output.out


def test_previous_recordings_without_offsets_keep_video_time(tmp_path, capsys):
    video = signal_clip(tmp_path)
    video.with_suffix(".json").write_text("{}", encoding="utf-8")
    assert main([str(video), "--roi", "60", "0", "10", "10"]) == 0
    out = capsys.readouterr().out
    assert "MP4" in out and "P=8.000" in out


def test_trace_from_another_session_is_not_trusted(tmp_path, capsys):
    video = signal_clip(tmp_path)
    video.with_suffix(".json").write_text(
        json.dumps({"session_id": "other", "capture_offsets_us": list(range(80))}),
        encoding="utf-8",
    )
    assert main([str(video), "--roi", "60", "0", "10", "10"]) == 1
    assert "capture_offsets_us" in capsys.readouterr().err


@pytest.mark.parametrize("marker", [None, 0, "false", False])
def test_broken_capture_clock_metadata_never_falls_back_to_mp4(
    tmp_path, capsys, marker
):
    video = signal_clip(tmp_path)
    meta = {"session_id": video.stem, "capture_time_estimated": marker}
    if marker is not False:
        meta["capture_offsets_us"] = [i * 200_000 for i in range(80)]
    video.with_suffix(".json").write_text(json.dumps(meta), encoding="utf-8")
    assert main([str(video), "--roi", "60", "0", "10", "10"]) == 1
    output = capsys.readouterr()
    assert "capture" in output.err and "P=" not in output.out


def test_no_measured_interval_must_not_report_calibration(tmp_path, capsys):
    video = signal_clip(tmp_path)
    assert main([str(video), "--roi", "0", "26", "12", "10"]) == 1
    assert "two green starts" in capsys.readouterr().err


def test_measured_period_outside_window_requires_recalibration(tmp_path, capsys):
    video = signal_clip(tmp_path)
    assert (
        main([str(video), "--roi", "60", "0", "10", "10", "--cycle-length-s", "12"])
        == 1
    )
    out = capsys.readouterr().out
    assert "P=8.000" in out and "outside" in out


@pytest.mark.parametrize("roi", [["-1", "0", "8", "8"], ["0", "0", "8", "0"]])
def test_invalid_roi_rejected_before_decoding(roi, capsys):
    with pytest.raises(SystemExit) as exc:
        main(["unknown.mp4", "--roi", *roi])
    assert exc.value.code == 2 and "roi" in capsys.readouterr().err


def test_out_of_bounds_signal_is_not_a_valid_measurement(tmp_path, capsys):
    assert main([str(signal_clip(tmp_path)), "--roi", "69", "0", "20", "20"]) == 1
    assert "outside" in capsys.readouterr().err
