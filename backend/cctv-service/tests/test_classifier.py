import joblib
import pytest
from sklearn.tree import DecisionTreeClassifier

from src.classifier import Classifier
from tests.test_state import cycle


def test_absent_model_is_reported_and_empty_queue_skips_model(tmp_path):
    model = Classifier(tmp_path / "missing.joblib")
    assert not model.model_loaded
    assert not model.predict(cycle(0, queued=0, crossed=0))
    with pytest.raises(RuntimeError):
        model.predict(cycle(0))


def test_predict_uses_ratio_then_crossed(tmp_path):
    tree = DecisionTreeClassifier(random_state=0).fit(
        [[0, 3], [1, 0], [0.5, 1], [0.5, 4]], [0, 1, 1, 0]
    )
    path = tmp_path / "tree.joblib"
    joblib.dump(tree, path)
    clf = Classifier(path)
    assert clf.model_loaded
    assert clf.predict(cycle(0, queued=2, crossed=1))
    assert not clf.predict(cycle(0, queued=8, crossed=4))
