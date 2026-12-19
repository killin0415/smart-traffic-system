"""Validated, pixel-space camera calibration and service paths."""

import json
import math
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
)

ROOT = Path(__file__).resolve().parent.parent
CAMERAS = ROOT / "config/cameras.json"
LABELS = ROOT / "dataset/labels.csv"
SPLITS = ROOT / "dataset/splits.json"
MODEL = ROOT / "models/queue_tree.joblib"
REPORTS = ROOT / "reports"
WARMUP_S = 1.0


def clips_dir() -> Path:
    return Path(os.getenv("CCTV_CLIPS_DIR", ROOT.parent.parent / "data/cctv/clips"))


def positive_env(key: str, default: float) -> float:
    value = float(os.getenv(key, default))
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{key} must be positive and finite")
    return value


def safe_id(value: str) -> str:
    if (
        not isinstance(value, str)
        or value in {"", ".", ".."}
        or re.search(r'[\s/\\?#%\x00-\x1f\x7f:<>|*"]', value)
    ):
        raise ValueError("expected a single safe path segment")
    return value


def session_id(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{8}T[0-9]{6}", value):
        raise ValueError("expected YYYYMMDDTHHMMSS")
    datetime.strptime(value, "%Y%m%dT%H%M%S")
    return value


def duration(value: int) -> int:
    if type(value) is not int or not 1 <= value <= 150:
        raise ValueError("duration must be an integer in 1–150 seconds")
    return value


SessionId = Annotated[str, AfterValidator(session_id)]
Pixel = Annotated[int, Field(ge=0)]
Point = Annotated[list[Pixel], Field(min_length=2, max_length=2)]


class Intersection(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class Camera(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    camera_id: Annotated[str, AfterValidator(safe_id)]
    ccd_id: Annotated[str, AfterValidator(safe_id)]
    name: str
    intersection: Intersection
    approach_bearing_deg: float = Field(ge=0, lt=360)
    cycle_length_s: float = Field(gt=0)
    lane_polygon: list[Point] = Field(min_length=3)
    stop_line: list[Point] = Field(min_length=2, max_length=2)
    upstream_side_point: Point
    signal_roi: list[Pixel] | None
    replay_clips: list[SessionId]

    @field_validator("name")
    @classmethod
    def validate_name(cls, value):
        if not value.strip():
            raise ValueError("empty name")
        return value.strip()

    @field_validator("signal_roi")
    @classmethod
    def validate_roi(cls, value):
        if value is not None and (len(value) != 4 or min(value[2:]) <= 0):
            raise ValueError("expected [x, y, positive width, positive height]")
        return value

    @field_validator("stop_line")
    @classmethod
    def validate_line(cls, value):
        if value[0] == value[1]:
            raise ValueError("stop_line needs distinct endpoints")
        return value

    def model_post_init(self, context):
        if self.side(self.upstream_side_point) == 0:
            raise ValueError("upstream_side_point must not lie on stop_line")

    def side(self, point) -> float:
        (x1, y1), (x2, y2) = self.stop_line
        return (x2 - x1) * (point[1] - y1) - (y2 - y1) * (point[0] - x1)


def load_cameras(path: Path = CAMERAS) -> list[Camera]:
    rows = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(rows, list):
        raise ValueError(f"{path}: expected a list of cameras")  # noqa: TRY004 - invalid file contents
    cameras = {}
    for number, row in enumerate(rows, 1):
        try:
            camera = Camera.model_validate(row)
        except ValidationError as exc:
            key = row.get("camera_id") if isinstance(row, dict) else None
            errors = "; ".join(
                f"{'.'.join(map(str, err['loc']))}: {err['msg']}"
                for err in exc.errors()
            )
            raise ValueError(f"camera {key or number}: {errors}") from exc
        if camera.camera_id in cameras:
            raise ValueError(f"{camera.camera_id}: duplicate camera_id")
        cameras[camera.camera_id] = camera
    return list(cameras.values())
