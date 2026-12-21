"""Strict wire validation. Preserve UTC text for exact snapshot lookup."""

import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

QueueState = Literal["clear", "queued", "congested", "offline", "stale"]
TrafficLevel = Literal["light", "moderate", "heavy"]
OfflineReason = Literal[
    "camera_not_responding",
    "rate_limited",
    "poll_timeout",
    "stream_open_failed",
    "frame_timeout",
    "segment_ended",
    "stopped",
]


def _utc(value: str) -> str:
    if not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|\+00:00)", value
    ):
        raise ValueError("expected an ISO 8601 UTC timestamp")
    datetime.fromisoformat(value)  # also check calendar and clock ranges
    return value


Timestamp = Annotated[str, AfterValidator(_utc)]
# A larger count would make the complete route/chat response unreadable by
# the gateway's Kotlin Int fields, even for an otherwise valid route.
Count = Annotated[int, Field(ge=0, le=2**31 - 1)]


class QueueCycle(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")
    green_start: Timestamp
    green_end: Timestamp
    queued_at_green_start: Count
    crossed_during_green: Count
    remaining_at_green_end: Count
    uncleared: bool

    @model_validator(mode="after")
    def check_cycle(self):
        if datetime.fromisoformat(self.green_start) >= datetime.fromisoformat(self.green_end):
            raise ValueError("green_start must precede green_end")
        if self.queued_at_green_start != self.crossed_during_green + self.remaining_at_green_end:
            raise ValueError(
                "queued_at_green_start must equal crossed_during_green + remaining_at_green_end"
            )
        if not self.queued_at_green_start and self.uncleared:
            raise ValueError("uncleared cannot be true for an empty queue")
        return self


class QueueEvent(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False, frozen=True, extra="forbid")
    camera_id: str
    name: str
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    approach_bearing_deg: float = Field(ge=0, lt=360)
    state: QueueState
    consecutive_uncleared: Count
    cycle_length_s: Annotated[float, Field(gt=0)] | None
    cycles: tuple[QueueCycle, ...] = Field(max_length=2)
    snapshot_url: str | None
    observed_at: Timestamp
    reason: OfflineReason | None
    source: Literal["replay", "live"]

    @field_validator("camera_id")
    @classmethod
    def path_segment(cls, value):
        if value in {"", ".", ".."} or re.search(r"[\s/\\?#%\x00-\x1f\x7f]", value):
            raise ValueError("expected a single camera path segment")
        return value

    @field_validator("name")
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError("blank name")
        # JSON escapes can carry lone surrogates even in a UTF-8 Kafka value.
        value.encode("utf-8")
        return value.strip()

    @field_validator("cycles", mode="before")
    @classmethod
    def freeze_cycles(cls, value):
        if not isinstance(value, list):
            raise ValueError("expected a JSON array")
        return tuple(value)

    @model_validator(mode="after")
    def check_state(self):
        if self.state == "stale":
            raise ValueError("state stale is local only")
        expected = {"offline": 0, "clear": 0, "queued": 1, "congested": 2}[self.state]
        if min(self.consecutive_uncleared, 2) != expected:
            raise ValueError("consecutive_uncleared inconsistent with state")
        if self.state == "offline":
            if (
                self.reason is None
                or self.cycles
                or self.cycle_length_s is not None
                or self.snapshot_url is not None
            ):
                raise ValueError(
                    "offline needs reason, empty cycles and null cycle_length_s / snapshot_url"
                )
            return self
        if self.reason is not None:
            raise ValueError("reason must be null for an active source")
        if self.snapshot_url != f"/cctv/cameras/{self.camera_id}/snapshot.jpg":
            raise ValueError("snapshot_url must target this camera_id")
        if len(self.cycles) != max(1, expected) or any(
            c.uncleared != bool(expected) for c in self.cycles
        ):
            raise ValueError("cycles length or uncleared inconsistent with state")
        if expected == 2 and datetime.fromisoformat(self.cycles[0].green_end) > datetime.fromisoformat(
            self.cycles[1].green_start
        ):
            raise ValueError("cycles overlap or are not in chronological order")
        if self.instant != datetime.fromisoformat(self.cycles[-1].green_end):
            raise ValueError("observed_at must match the final green_end")
        return self

    @property
    def instant(self) -> datetime:
        return datetime.fromisoformat(self.observed_at)

    @property
    def traffic_level(self) -> TrafficLevel | None:
        """Route cost tier, independent of whether the classifier saw clearance."""
        if not self.cycles:  # offline or expired, not an observation of an empty road
            return None
        latest = self.cycles[-1]
        if latest.queued_at_green_start >= 8 or self.consecutive_uncleared >= 2:
            return "heavy"
        if (
            latest.queued_at_green_start <= 1
            and latest.remaining_at_green_end == 0
            and not latest.uncleared
        ):
            return "light"
        return "moderate"
