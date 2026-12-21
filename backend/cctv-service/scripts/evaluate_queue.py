"""Evaluate every held-out cycle; empty detections still count."""

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.classifier import Classifier
from src.dataset import SCENARIOS
from src.offline import dataset, extract, options


def evaluate(samples, counts, model):
    matrix = Counter(dict.fromkeys(["TP", "FP", "FN", "TN"], 0))
    errors, mistakes = defaultdict(list), []
    for sample in samples:
        truth, cycle = sample.label, sample.cycle
        prediction = model.predict(cycle)
        error = abs(cycle.remaining_at_green_end - truth.remaining_at_green_end)
        errors[truth.scenario].append(error)
        key = ("T" if prediction == truth.uncleared else "F") + (
            "P" if prediction else "N"
        )
        matrix[key] += 1
        if prediction != truth.uncleared:
            mistakes.append(
                {
                    "session_id": truth.session_id,
                    "cycle_idx": truth.cycle_idx,
                    "error": key,
                    "remaining": cycle.remaining_at_green_end,
                    "label_remaining": truth.remaining_at_green_end,
                }
            )
    tp, fp, fn = matrix["TP"], matrix["FP"], matrix["FN"]
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.0
    mae = mean(n for group in errors.values() for n in group)
    targets = {"mae": mae <= 2, "f1": f1 >= 0.8}
    return {
        "cycles": len(samples),
        "mae": mae,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "confusion": dict(matrix),
        "mae_by_scenario": {
            s: mean(errors[s]) if errors[s] else None for s in sorted(SCENARIOS)
        },
        "confirmed_tracks": dict(counts),
        "misclassified": mistakes,
        "targets": targets,
        "result": "PASS" if all(targets.values()) else "FAIL",
    }


def markdown(report):
    lines = [
        f"# 車列測試集評估：{report['result']}",
        "",
        f"測試週期：{report['cycles']}（含空車列）；正類為 uncleared = 1。",
        "本檔每次評估都會重寫；誤判原因的人工分析請寫在同目錄的 `error-analysis.md`。",
        "",
        "|指標|實測值|門檻|結果|",
        "|---|---:|---:|---|",
    ]
    for key, limit in [("mae", "≤ 2 輛"), ("f1", "≥ 0.80")]:
        verdict = "PASS" if report["targets"][key] else "FAIL"
        lines.append(f"|{key.upper()}|{report[key]:.6f}|{limit}|{verdict}|")
    lines += [
        "",
        f"precision = {report['precision']:.6f}；recall = {report['recall']:.6f}",
        "",
    ]
    for title, key in [
        ("混淆矩陣", "confusion"),
        ("分情境 MAE（輛）", "mae_by_scenario"),
        ("已確認的車輛追蹤（同片段、同 ID 計一次）", "confirmed_tracks"),
    ]:
        lines.extend([f"## {title}", ""])
        for name, value in report[key].items():
            lines.append(f"- {name}：{value if value is not None else '無樣本'}")
        lines.append("")
    lines.extend(
        [
            "## 誤判週期",
            "",
            "|session_id|cycle_idx|類型|剩餘車數（預測／標註）|",
            "|---|---:|---|---:|",
        ]
    )
    for m in report["misclassified"]:
        lines.append(
            f"|{m['session_id']}|{m['cycle_idx']}|{m['error']}|{m['remaining']} / {m['label_remaining']}|"
        )
    if not report["misclassified"]:
        lines.append("本次沒有分類誤判。")
    return "\n".join(lines) + "\n"


def main(argv=None):
    args = options(argv)
    try:
        model = Classifier(args.model)
        if not model.model_loaded:
            raise ValueError(
                "missing queue model; run scripts/train_queue_classifier.py first"
            )
        samples, counts = extract(dataset(args).test)
        report = evaluate(samples, counts, model)
        args.reports.mkdir(parents=True, exist_ok=True)
        (args.reports / "evaluation.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        (args.reports / "evaluation.md").write_text(markdown(report), encoding="utf-8")
        print(f"{report['result']} MAE={report['mae']:.4f}, F1={report['f1']:.4f}")
        return int(report["result"] != "PASS")
    except (ValueError, OSError) as exc:
        print(f"Evaluation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
