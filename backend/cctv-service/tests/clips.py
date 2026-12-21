"""Small media fixtures, never used to train the shipped service."""

import csv
import json
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import numpy as np

COLUMNS = (
    "camera_id",
    "session_id",
    "cycle_idx",
    "green_start_s",
    "green_end_s",
    "queued_at_green_start",
    "remaining_at_green_end",
    "uncleared",
    "scenario",
)
START = datetime.fromisoformat("2026-11-01T08:00:00+08:00")


def session(offset=0):
    return (START + timedelta(seconds=offset)).strftime("%Y%m%dT%H%M%S")


def make_clip(
    root, offset=0, *, seconds=5, fps=5, video=True, camera="T000123", **changes
):
    sid = session(offset)
    folder = Path(root) / camera
    folder.mkdir(exist_ok=True, parents=True)
    meta = {
        "camera_id": camera,
        "ccd_id": "001",
        "session_id": sid,
        "started_at": (START + timedelta(seconds=offset)).isoformat(),
        "duration_s": seconds,
        "fps": fps,
        "width": 80,
        "height": 64,
        "truncated": False,
    }
    meta.update(changes)
    (folder / f"{sid}.json").write_text(json.dumps(meta), encoding="utf-8")
    if video:
        path = folder / f"{sid}.mp4"
        writer = cv2.VideoWriter(
            str(path), cv2.VideoWriter_fourcc(*"mp4v"), float(fps), (80, 64)
        )
        assert writer.isOpened()
        try:
            for i in range(round(seconds * fps)):
                writer.write(np.full((64, 80, 3), (i % 12) * 20, dtype=np.uint8))
        finally:
            writer.release()
    return sid


def row(offset=0, **changes):
    return dict(
        {
            "camera_id": "T000123",
            "session_id": session(offset),
            "cycle_idx": 1,
            "green_start_s": 1,
            "green_end_s": 3,
            "queued_at_green_start": 2,
            "remaining_at_green_end": 1,
            "uncleared": 1,
            "scenario": "congested",
        },
        **changes,
    )


def labels(root, rows):
    path = root / "labels.csv"
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return path


def dataset_files(root):
    rows = []
    for i in range(60):
        make_clip(root, 90 * i, video=False)
        rows.append(
            row(
                90 * i,
                scenario=["smooth", "normal_wait", "congested"][i % 3],
                uncleared=i % 2,
                remaining_at_green_end=i % 2,
            )
        )
    splits = {
        "dev": [r["session_id"] for r in rows[:40]],
        "test": [r["session_id"] for r in rows[40:]],
    }
    return rows, splits


def write_dataset(root, rows, splits):
    labels(root, rows)
    path = root / "splits.json"
    path.write_text(json.dumps(splits), encoding="utf-8")
    return root / "labels.csv", path
