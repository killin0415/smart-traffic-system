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
