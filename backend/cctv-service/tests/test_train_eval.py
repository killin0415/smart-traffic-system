import json
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import joblib
import pytest

from scripts import evaluate_queue, train_queue_classifier
from src import offline
from src.taipei_player import StreamOpenFailed
from src.tracker import Track
from tests.clips import START, dataset_files, make_clip, write_dataset
from tests.test_state import cycle


@pytest.fixture
def data(tmp_path, config_file):
    rows, parts = dataset_files(tmp_path)
    # This unlabelled bridge must never enter training/evaluation.
    make_clip(tmp_path, 9000, video=False, no_valid_cycle=True)
    labels, splits = write_dataset(tmp_path, rows, parts)
    model = tmp_path / "tree.joblib"
    args = [
        "--cameras",
        str(config_file),
        "--clips-dir",
        str(tmp_path),
        "--labels",
        str(labels),
        "--splits",
        str(splits),
        "--model",
        str(model),
        "--reports",
        str(tmp_path),
    ]
    return args, model, parts


@pytest.fixture
def fake_vision(monkeypatch):
    calls = []
    mode = {"zero": set(), "mistakes": set(), "bad": set(), "missing": set()}

    class Reader:
        def __init__(self, clips):
            (self.clip,) = clips

        def frames(self, stop, *, once, realtime):
            assert once and not realtime
            sid = self.clip.session_id
            calls.append(sid)
            if sid in mode["bad"]:
                raise StreamOpenFailed("corrupt")
            yield self.clip
            yield self.clip

    class Analysis:
        def __init__(self, camera):
            self.last = None

        def process(self, clip):
            sid = clip.session_id
            tracks = [Track("9", (0, 0, 10, 10), "motorcycle")]
            # Independent test oracle keyed on clip time, not the true label.
            index = (
                datetime.fromisoformat(clip.started_at.isoformat()) - START
            ).total_seconds() / 90
            remaining = int(index) % 2
            if sid in mode["mistakes"]:
                remaining = 8 if not remaining else 0
            queued = 10 if sid not in mode["zero"] else 0
            result = replace(
                cycle(1, queued=queued, crossed=max(0, queued - remaining)), cycle_idx=1
            )
            completed = (
                [] if self.last == sid or sid in mode["missing"] else [(result, None)]
            )
            self.last = sid
            return SimpleNamespace(
                sample=SimpleNamespace(tracks=tracks), completed=completed
            )

    monkeypatch.setattr(offline, "ReplaySource", Reader)
    monkeypatch.setattr(offline, "Analyzer", Analysis)
    return calls, mode


def test_training_dev_only_evaluation_test_only_and_pass(data, fake_vision, tmp_path):
    args, model, parts = data
    calls, mode = fake_vision
    mode["zero"].add(parts["dev"][0])
    assert train_queue_classifier.main(args) == 0
    assert calls == parts["dev"]
    fitted = joblib.load(model)
    assert fitted.tree_.n_node_samples[0] == 39
    assert (fitted.max_depth, fitted.class_weight, fitted.random_state) == (
        3,
        "balanced",
        0,
    )
    assert "|---" in (tmp_path / "queue_tree.txt").read_text()
    calls.clear()
    mode["zero"].add(parts["test"][1])
    assert evaluate_queue.main(args) == 0
    assert calls == parts["test"]
    report = json.loads((tmp_path / "evaluation.json").read_text())
    assert report["result"] == "PASS" and report["cycles"] == 20
    assert report["confusion"] == {"TP": 9, "FP": 0, "FN": 1, "TN": 10}
    assert (
        report["mae"] == 0.05 and report["precision"] == 1 and report["recall"] == 0.9
    )
    assert report["f1"] == pytest.approx(18 / 19)
    assert report["confirmed_tracks"] == {
        "motorcycle": 20,
        "car": 0,
        "bus": 0,
        "truck": 0,
    }
    assert set(report["mae_by_scenario"]) == {"smooth", "normal_wait", "congested"}
    (mistake,) = report["misclassified"]
    assert mistake["session_id"] == parts["test"][1] and mistake["cycle_idx"] == 1
    text = (tmp_path / "evaluation.md").read_text(encoding="utf-8")
    assert all(
        x in text
        for x in (
            "PASS",
            mistake["session_id"],
            "precision",
            "recall",
            "motorcycle",
            "TP",
        )
    )


@pytest.mark.parametrize("scope", ["all", "one_class"])
def test_after_empty_filter_never_borrows_test_rows(data, fake_vision, scope, capsys):
    args, model, parts = data
    calls, mode = fake_vision
    mode["zero"].update(parts["dev"] if scope == "all" else parts["dev"][1::2])
    assert train_queue_classifier.main(args) == 1
    assert not model.exists() and "dev" in capsys.readouterr().err
    assert calls == parts["dev"]


@pytest.mark.parametrize("mode_key", ["missing", "bad"])
@pytest.mark.parametrize("action", ["dev", "test"])
def test_incomplete_features_are_fatal(data, fake_vision, mode_key, action, capsys):
    args, _model, parts = data
    _calls, mode = fake_vision
    if action == "test":
        assert train_queue_classifier.main(args) == 0
    bad = parts[action][1]
    mode[mode_key].add(bad)
    fn = train_queue_classifier.main if action == "dev" else evaluate_queue.main
    assert fn(args) == 1
    assert bad in capsys.readouterr().err


def test_missing_model_returns_actionable_error(data, capsys):
    args, _, _ = data
    assert evaluate_queue.main(args) == 1
    assert "train_queue_classifier.py" in capsys.readouterr().err


def test_report_on_failure_and_independent_thresholds(data, fake_vision, tmp_path):
    args, _model, parts = data
    _calls, mode = fake_vision
    assert train_queue_classifier.main(args) == 0
    mode["mistakes"].update(parts["test"])
    assert evaluate_queue.main(args) == 1
    report = json.loads((tmp_path / "evaluation.json").read_text())
    assert report["mae"] > 2 and report["f1"] < 0.8
    assert report["result"] == "FAIL" and not any(report["targets"].values())
    assert "FAIL" in (tmp_path / "evaluation.md").read_text(encoding="utf-8")
    mode["mistakes"].clear()
    mode["zero"].update(parts["test"][1::2])
    assert evaluate_queue.main(args) == 1
    report = json.loads((tmp_path / "evaluation.json").read_text())
    assert report["targets"] == {"mae": True, "f1": False}


def test_opens_only_selected_video_and_shares_runtime_cycle_logic(
    camera, tmp_path, monkeypatch
):
    from src.dataset import load_playlist
    from tests.clips import labels, row
    from tests.test_pipeline import fake_analysis

    sid = make_clip(tmp_path)
    clips = load_playlist(camera, [sid], tmp_path, labels(tmp_path, [row()]))
    monkeypatch.setattr(offline, "Analyzer", fake_analysis)
    samples, counts = offline.extract(clips)
    (example,) = samples
    assert example.cycle.queued_at_green_start == 1
    assert example.cycle.remaining_at_green_end == 1 and counts["car"] == 1
    clips[0].path.write_bytes(b"damaged")
    with pytest.raises(ValueError, match=sid):
        offline.extract(clips)


def test_manual_error_analysis_survives_another_evaluation(data, fake_vision, tmp_path):
    args, _model, _parts = data
    assert train_queue_classifier.main(args) == 0
    analysis = tmp_path / "error-analysis.md"
    analysis.write_text("遮擋：20261101T080000", encoding="utf-8")
    assert evaluate_queue.main(args) == 0
    # The generated report is replaced each time, so it names the durable file.
    assert analysis.name in (tmp_path / "evaluation.md").read_text(encoding="utf-8")
    assert analysis.read_text(encoding="utf-8") == "遮擋：20261101T080000"
