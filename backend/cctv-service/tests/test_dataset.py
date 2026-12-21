import pytest

from src.dataset import load_playlist, validate_dataset
from tests.clips import dataset_files, labels, make_clip, row, session, write_dataset


def test_replay_uses_only_selected_rows_and_sidecars(tmp_path, camera):
    a = make_clip(tmp_path, cycle_length_s=80)
    b = make_clip(tmp_path, 10, no_valid_cycle=True)
    c = make_clip(tmp_path, 20)
    path = labels(tmp_path, [row(), row(20, green_end_s=5), row(60, green_start_s=-1)])
    clips = load_playlist(camera, [a, b, c], tmp_path, path)
    assert [len(x.labels) for x in clips] == [1, 0, 1]
    assert [x.cycle_length_s for x in clips] == [80, 90, 90]


@pytest.mark.parametrize(
    "change",
    [
        {"green_start_s": 0.8},
        {"green_end_s": 1},
        {"green_end_s": 5.1},
        {"green_end_s": "NaN"},
        {"cycle_idx": -1},
        {"queued_at_green_start": 1.5},
        {"remaining_at_green_end": -1},
        {"remaining_at_green_end": 3},
        {"uncleared": 2},
        {"scenario": "unknown"},
        {"queued_at_green_start": "2.0"},
    ],
)
def test_bad_annotation_names_line_and_session(tmp_path, camera, change):
    sid = make_clip(tmp_path)
    with pytest.raises(ValueError) as info:
        load_playlist(camera, [sid], tmp_path, labels(tmp_path, [row(**change)]))
    assert "2" in str(info.value) and sid in str(info.value)


@pytest.mark.parametrize(
    "other", [row(), row(cycle_idx=2, green_start_s=2, green_end_s=4)]
)
def test_duplicate_or_overlapping_label(tmp_path, camera, other):
    sid = make_clip(tmp_path)
    with pytest.raises(ValueError, match="3"):
        load_playlist(camera, [sid], tmp_path, labels(tmp_path, [row(), other]))


@pytest.mark.parametrize("line", [0, 1])
def test_duplicate_header_or_extra_value_cannot_silently_reassign_labels(
    tmp_path, camera, line
):
    sid = make_clip(tmp_path)
    path = labels(tmp_path, [row()])
    data = path.read_text(encoding="utf-8").splitlines()
    if line == 0:
        data[0] += ",uncleared"
    data[1] += ",0"
    path.write_text("\n".join(data), encoding="utf-8")
    with pytest.raises(ValueError, match=rf"(row |:){line + 1}.*columns"):
        load_playlist(camera, [sid], tmp_path, path)


def test_sidecar_local_timestamp_keeps_subseconds(tmp_path, camera):
    sid = make_clip(tmp_path, started_at="2026-11-01T08:00:00.234567+08:00")
    (clip,) = load_playlist(camera, [sid], tmp_path, labels(tmp_path, [row()]))
    assert clip.started_at.microsecond == 234567


@pytest.mark.parametrize(
    "meta",
    [
        {"camera_id": "bad"},
        {"ccd_id": "002"},
        {"session_id": "bad"},
        {"started_at": "2026-01-01T00:00:00"},
        {"started_at": "2026-11-01T09:00:00+08:00"},
        {"fps": True},
        {"width": -1},
        {"cycle_length_s": 0},
        {"cycle_length_s": None},
        {"duration_s": 0},
        {"no_valid_cycle": "true"},
        {"no_valid_cycle": True},
        {"truncated": 1},
    ],
)
def test_sidecar_fields_and_empty_marker_conflict(tmp_path, camera, meta):
    sid = make_clip(tmp_path, **meta)
    with pytest.raises(ValueError, match=sid):
        load_playlist(camera, [sid], tmp_path, labels(tmp_path, [row()]))


@pytest.mark.parametrize("marked", [True, False])
def test_all_empty_or_missing_labels(tmp_path, camera, marked):
    sid = make_clip(tmp_path, no_valid_cycle=marked)
    with pytest.raises(ValueError, match=sid):
        load_playlist(camera, [sid], tmp_path, labels(tmp_path, []))


def test_reversed_overlapping_and_missing_files(tmp_path, camera):
    a, b, c = (make_clip(tmp_path, n) for n in (0, 4, 10))
    path = labels(tmp_path, [row(n) for n in (0, 4, 10)])
    for ids in ([c, a], [a, b], [a, a]):
        with pytest.raises(ValueError, match=ids[-1]):
            load_playlist(camera, ids, tmp_path, path)
    with pytest.raises(FileNotFoundError) as info:
        load_playlist(camera, [a, session(40), session(50)], tmp_path, path)
    assert all(session(s) in str(info.value) for s in [40, 50])


def test_full_validation_needs_only_metadata(tmp_path, camera):
    rows, splits = dataset_files(tmp_path)
    result = validate_dataset(
        [camera], tmp_path, *write_dataset(tmp_path, rows, splits)
    )
    assert len(result.dev) == 40 and len(result.test) == 20
    assert result.dev[0].labels[0].green_start_s == 1


@pytest.mark.parametrize(
    "bad",
    [
        "cross",
        "repeat",
        "missing",
        "unknown",
        "empty",
        "too_few",
        "scenario",
        "test_size",
        "positive",
        "marked",
        "demo",
    ],
)
def test_scale_and_group_validation(tmp_path, camera, bad):
    rows, splits = dataset_files(tmp_path)
    dev, test = splits["dev"], splits["test"]
    if bad == "cross":
        dev.append(test[0])
    if bad == "repeat":
        dev.append(dev[0])
    if bad == "missing":
        test.pop()
    if bad == "unknown":
        dev.append(session(99999))
    if bad == "empty":
        test.extend(dev)
        dev.clear()
    if bad == "too_few":
        dev.pop(0)
        rows.pop(0)
    if bad == "scenario":
        for r in rows:
            r["scenario"] = "smooth"
    if bad == "test_size":
        dev.append(test.pop())
    if bad == "positive":
        for r in rows[-20:]:
            r["uncleared"] = 0
    if bad == "marked":
        make_clip(tmp_path, video=False, no_valid_cycle=True)
    if bad == "demo":
        camera.replay_clips = [dev[-1], test[0]]
    with pytest.raises(ValueError):
        validate_dataset([camera], tmp_path, *write_dataset(tmp_path, rows, splits))


def trace(speed=1.0, *, gap=0.0):
    """Capture clock of the default 5 s, 5 fps clip, in microseconds."""
    return [round((i / 5 * speed + (gap if i >= 12 else 0)) * 1e6) for i in range(25)]


@pytest.mark.parametrize(
    "meta",
    [
        {"capture_offsets_us": trace()},
        {"capture_offsets_us": trace(1.04), "capture_time_estimated": False},
        {},  # older or synthetic media has nothing to compare
    ],
)
def test_labelled_clip_keeps_a_matching_capture_clock(tmp_path, camera, meta):
    sid = make_clip(tmp_path, **meta)
    (clip,) = load_playlist(camera, [sid], tmp_path, labels(tmp_path, [row()]))
    assert clip.session_id == sid


@pytest.mark.parametrize(
    "meta, reason",
    [
        ({"capture_offsets_us": trace(2)}, "drift"),  # dropped frames
        ({"capture_offsets_us": trace(0.6)}, "drift"),  # nominal FPS too low
        ({"capture_offsets_us": trace(gap=0.9)}, "gap"),
        ({"capture_offsets_us": trace()[:-1]}, "capture_offsets_us"),
        (
            {"capture_offsets_us": trace(), "capture_time_estimated": True},
            "estimated",
        ),
    ],
)
def test_distorted_clip_cannot_be_replayed_or_scored(tmp_path, camera, meta, reason):
    rows, splits = dataset_files(tmp_path)
    paths = write_dataset(tmp_path, rows, splits)
    sid = make_clip(tmp_path, video=False, **meta)
    with pytest.raises(ValueError, match=rf"{sid}: .*{reason}"):
        validate_dataset([camera], tmp_path, *paths)
    make_clip(tmp_path, **meta)
    with pytest.raises(ValueError, match=rf"{sid}: .*{reason}"):
        load_playlist(camera, [sid], tmp_path, paths[0])


def test_distorted_bridge_clip_has_no_cycle_to_mistime(tmp_path, camera):
    a = make_clip(tmp_path)
    b = make_clip(tmp_path, 10, no_valid_cycle=True, capture_offsets_us=trace(2, gap=3))
    path = labels(tmp_path, [row()])
    assert len(load_playlist(camera, [a, b], tmp_path, path)) == 2
