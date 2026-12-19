"""Shared annotation validation. Full dataset checks do not decode any video."""

import csv
import json
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from src.config import LABELS, SPLITS, WARMUP_S, Camera, clips_dir, safe_id, session_id

SCENARIOS = {"smooth", "normal_wait", "congested"}


@dataclass(frozen=True)
class Label:
    camera_id: str
    session_id: str
    cycle_idx: int
    green_start_s: float
    green_end_s: float
    queued_at_green_start: int
    remaining_at_green_end: int
    uncleared: bool
    scenario: str


@dataclass(frozen=True)
class Clip:
    path: Path
    camera: Camera
    session_id: str
    started_at: datetime
    duration_s: float
    fps: float
    width: int
    height: int
    cycle_length_s: float
    labels: tuple[Label, ...]


@dataclass(frozen=True)
class Dataset:
    dev: list[Clip]
    test: list[Clip]


class _Sidecar(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    camera_id: str
    ccd_id: str
    session_id: str
    started_at: str
    duration_s: float = Field(gt=0, le=150)
    fps: float = Field(gt=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    truncated: bool
    no_valid_cycle: bool = False
    cycle_length_s: float | None = Field(default=None, gt=0)


def _label(row: dict) -> Label:
    def count(key):
        value = row[key]
        if not value or not value.isascii() or not value.isdigit():
            raise ValueError(f"{key} must be a nonnegative integer")
        return int(value)

    start, end = float(row["green_start_s"]), float(row["green_end_s"])
    if not WARMUP_S <= start < end or not math.isfinite(end):
        raise ValueError("expected 1 <= green_start_s < green_end_s")
    queued = count("queued_at_green_start")
    remaining = count("remaining_at_green_end")
    if remaining > queued:
        raise ValueError("remaining_at_green_end exceeds queued_at_green_start")
    if row["uncleared"] not in {"0", "1"}:
        raise ValueError("uncleared must be 0 or 1")
    if row["scenario"] not in SCENARIOS:
        raise ValueError("invalid scenario")
    return Label(
        safe_id(row["camera_id"]),
        session_id(row["session_id"]),
        count("cycle_idx"),
        start,
        end,
        queued,
        remaining,
        row["uncleared"] == "1",
        row["scenario"],
    )


def _read_rows(path, only=None):
    groups = defaultdict(list)
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        # DictReader silently overwrites duplicate column names.
        columns = reader.fieldnames or []
        if len(columns) != len(Label.__annotations__) or set(columns) != set(
            Label.__annotations__
        ):
            raise ValueError(f"{path}:1: invalid label columns")
        for number, row in enumerate(reader, 2):
            key = row.get("camera_id"), row.get("session_id")
            if only is not None and key not in only:
                continue
            try:
                if None in row or None in row.values():
                    raise ValueError("wrong number of label columns")
                label = _label(row)
            except (ValueError, TypeError) as exc:
                raise ValueError(f"{key[1]} row {number}: {exc}") from exc
            groups[key].append((number, label))
    return groups


def _clip(camera, sid, root, rows):
    path = root / camera.camera_id / f"{sid}.mp4"
    try:
        meta = _Sidecar.model_validate_json(
            path.with_suffix(".json").read_text(encoding="utf-8-sig")
        )
        started_at = datetime.fromisoformat(meta.started_at)
        if started_at.utcoffset() is None:
            raise ValueError("started_at needs a timezone")
        if started_at.strftime("%Y%m%dT%H%M%S") != sid:
            raise ValueError("started_at local time does not match session_id")
        if (meta.session_id, meta.camera_id, meta.ccd_id) != (
            sid,
            camera.camera_id,
            camera.ccd_id,
        ):
            raise ValueError("sidecar session_id/camera_id/ccd_id mismatch")
        if "cycle_length_s" in meta.model_fields_set and meta.cycle_length_s is None:
            raise ValueError("cycle_length_s must be positive when present")
        if meta.no_valid_cycle == bool(rows):
            raise ValueError(
                "no_valid_cycle conflicts with labels"
                if rows
                else "missing annotations"
            )
    except (ValueError, OSError) as exc:
        raise ValueError(f"{sid}: {exc}") from exc

    seen = set()
    labels = []
    for number, label in sorted(rows, key=lambda x: x[1].green_start_s):
        if label.cycle_idx in seen:
            raise ValueError(f"{sid} row {number}: duplicate cycle_idx")
        if label.green_end_s > meta.duration_s:
            raise ValueError(f"{sid} row {number}: green_end_s exceeds duration_s")
        if labels and labels[-1].green_end_s > label.green_start_s:
            raise ValueError(f"{sid} row {number}: overlapping green intervals")
        seen.add(label.cycle_idx)
        labels.append(label)
    return Clip(
        path,
        camera,
        sid,
        started_at,
        meta.duration_s,
        meta.fps,
        meta.width,
        meta.height,
        meta.cycle_length_s or camera.cycle_length_s,
        tuple(labels),
    )


def load_playlist(
    camera: Camera,
    session_ids: list[str],
    root: Path | None = None,
    labels_path: Path = LABELS,
) -> list[Clip]:
    """Preflight only this playlist, not other cameras or the training splits."""
    root = root or clips_dir()
    if not session_ids:
        raise ValueError("empty playlist")
    for sid in session_ids:
        session_id(sid)
    folder = root / camera.camera_id
    missing = [
        sid
        for sid in session_ids
        if not all((folder / f"{sid}.{ext}").is_file() for ext in ("mp4", "json"))
    ]
    if missing:
        raise FileNotFoundError("missing media or sidecar: " + ", ".join(missing))
    keys = [(camera.camera_id, sid) for sid in session_ids]
    try:
        groups = _read_rows(labels_path, set(keys))
    except OSError as exc:
        raise ValueError(f"{session_ids}: cannot read labels.csv") from exc
    clips = [_clip(camera, key[1], root, groups[key]) for key in keys]
    for before, after in pairwise(clips):
        if before.started_at + timedelta(seconds=before.duration_s) > after.started_at:
            raise ValueError(
                f"{after.session_id}: out of order or overlaps {before.session_id}"
            )
    if not any(clip.labels for clip in clips):
        raise ValueError(f"no valid cycles: {session_ids}")
    return clips


def validate_dataset(
    cameras: list[Camera],
    root: Path | None = None,
    labels_path: Path = LABELS,
    splits_path: Path = SPLITS,
) -> Dataset:
    """Use only annotations/metadata for integrity, never open the opposite split's images."""
    root = root or clips_dir()
    by_id = {c.camera_id: c for c in cameras}
    groups = _read_rows(labels_path)
    clips = {}
    for (camera_id, sid), rows in groups.items():
        if camera_id not in by_id:
            raise ValueError(f"{sid}: unknown camera_id {camera_id}")
        if sid in clips:
            raise ValueError(f"{sid}: session_id ambiguous across cameras")
        clips[sid] = _clip(by_id[camera_id], sid, root, rows)

    parts = json.loads(splits_path.read_text(encoding="utf-8-sig"))
    if not isinstance(parts, dict) or any(
        not isinstance(parts.get(key), list) or not parts[key]
        for key in ("dev", "test")
    ):
        raise ValueError("dev and test must both be nonempty session_id lists")
    ids = parts["dev"] + parts["test"]
    for sid in ids:
        session_id(sid)
    repeats = [sid for sid, n in Counter(ids).items() if n > 1]
    if repeats:
        raise ValueError(f"duplicate or cross-split session_id: {repeats}")
    if diff := set(clips).symmetric_difference(ids):
        raise ValueError(f"mismatched split session_id: {sorted(diff)}")
    dev, test = set(parts["dev"]), set(parts["test"])
    for camera in cameras:
        # A configured demo playlist is one recording group. Unlabelled
        # bridge clips are deliberately absent from both splits.
        if dev.intersection(camera.replay_clips) and test.intersection(
            camera.replay_clips
        ):
            raise ValueError(f"demo crosses splits: {camera.replay_clips}")
    all_labels = [label for clip in clips.values() for label in clip.labels]
    if len(all_labels) < 60:
        raise ValueError("need at least 60 labelled cycles")
    if missing := SCENARIOS - {label.scenario for label in all_labels}:
        raise ValueError(f"missing scenario: {sorted(missing)}")
    test_labels = [label for sid in test for label in clips[sid].labels]
    if len(test_labels) < 20:
        raise ValueError("test needs at least 20 cycles")
    if sum(label.uncleared for label in test_labels) < 5:
        raise ValueError("F1 needs at least 5 positive (uncleared) test cycles")
    return Dataset(
        [clips[sid] for sid in parts["dev"]], [clips[sid] for sid in parts["test"]]
    )
