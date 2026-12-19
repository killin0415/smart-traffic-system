"""Fit only on labelled development clips with an observed queue."""

import sys
from pathlib import Path

import joblib
from sklearn.tree import DecisionTreeClassifier, export_text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.classifier import FEATURE_NAMES, features
from src.offline import dataset, extract, options


def main(argv=None):
    args = options(argv)
    try:
        samples, _ = extract(dataset(args).dev)
        usable = [s for s in samples if s.cycle.queued_at_green_start]
        targets = [int(s.label.uncleared) for s in usable]
        if set(targets) != {0, 1}:
            raise ValueError(
                "dev needs both classes after excluding empty detections; collect more dev clips"
            )
        tree = DecisionTreeClassifier(
            max_depth=3, class_weight="balanced", random_state=0
        )
        tree.fit([features(s.cycle) for s in usable], targets)
        args.model.parent.mkdir(parents=True, exist_ok=True)
        args.reports.mkdir(parents=True, exist_ok=True)
        rules = export_text(tree, feature_names=FEATURE_NAMES, decimals=6)
        (args.reports / "queue_tree.txt").write_text(rules, encoding="utf-8")
        joblib.dump(tree, args.model)
        print(f"Trained on {len(usable)}/{len(samples)} dev cycles: {args.model}")
        return 0
    except (ValueError, OSError) as exc:
        print(f"Training failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
