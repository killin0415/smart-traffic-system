"""One ordered, bounded producer per camera worker."""

import json
import logging
import os

from confluent_kafka import Producer

from src.config import Camera

logger = logging.getLogger(__name__)
REASONS = {
    "camera_not_responding",
    "rate_limited",
    "poll_timeout",
    "stream_open_failed",
    "frame_timeout",
    "segment_ended",
    "stopped",
}


def build_event(camera: Camera, source: str, stats: dict, reason=None) -> dict:
    offline = stats["state"] == "offline"
    if source not in {"replay", "live"} or (
        reason not in REASONS if offline else reason is not None
    ):
        raise ValueError("invalid source or reason")
    return {
        "camera_id": camera.camera_id,
        "name": camera.name,
        "latitude": camera.intersection.lat,
        "longitude": camera.intersection.lng,
        "approach_bearing_deg": camera.approach_bearing_deg,
        **stats,
        "snapshot_url": None
        if offline
        else f"/cctv/cameras/{camera.camera_id}/snapshot.jpg",
        "source": source,
        "reason": reason,
    }


class Publisher:
    def __init__(self, producer=None):
        self.producer = producer

    def publish(self, event: dict):
        camera_id = event["camera_id"]

        def delivered(error, _message):
            if error is not None:
                logger.error("queue.event delivery failed for %s: %s", camera_id, error)

        try:
            if self.producer is None:
                self.producer = Producer(
                    {
                        "bootstrap.servers": os.getenv(
                            "KAFKA_BOOTSTRAP_SERVERS", "localhost:9092"
                        ),
                        "enable.idempotence": True,
                        "message.timeout.ms": 3000,
                    }
                )
            self.producer.produce(
                topic="queue.event",
                key=camera_id.encode(),
                value=json.dumps(event, ensure_ascii=False, allow_nan=False).encode(),
                on_delivery=delivered,
            )
            if self.producer.flush(1.0):
                logger.error(
                    "queue.event delivery pending for %s after bounded flush", camera_id
                )
        except Exception:
            logger.exception("queue.event publish failed for %s", camera_id)
