import json
import logging
from datetime import datetime
from unittest.mock import Mock

import pytest

from src.publisher import Publisher, build_event
from src.state import QueueState
from tests.test_state import add, cycle


def test_exact_wire_and_strict_event_times(camera):
    producer = Mock()
    producer.flush.return_value = 0
    pub = Publisher(producer)
    s = QueueState()
    data = [add(s, 0, False), add(s, 120), add(s, 240), s.offline(cycle(240).green_end)]
    for i, stats in enumerate(data):
        event = build_event(camera, "replay", stats, "stopped" if i == 3 else None)
        pub.publish(event)
    events = []
    for call in producer.produce.call_args_list:
        assert call.kwargs["topic"] == "queue.event"
        assert call.kwargs["key"] == b"T000123"
        event = json.loads(call.kwargs["value"])
        assert set(event) == {
            "camera_id",
            "name",
            "latitude",
            "longitude",
            "approach_bearing_deg",
            "state",
            "consecutive_uncleared",
            "cycle_length_s",
            "cycles",
            "snapshot_url",
            "observed_at",
            "reason",
            "source",
        }
        assert event["source"] == "replay" and event["name"] == camera.name
        observed = datetime.fromisoformat(event["observed_at"])
        assert observed.utcoffset().total_seconds() == 0
        if event["cycles"]:
            assert event["observed_at"] == event["cycles"][-1]["green_end"]
            assert event["snapshot_url"] == "/cctv/cameras/T000123/snapshot.jpg"
            assert event["reason"] is None
            for c in event["cycles"]:
                assert set(c) == {
                    "green_start",
                    "green_end",
                    "queued_at_green_start",
                    "crossed_during_green",
                    "remaining_at_green_end",
                    "uncleared",
                }
                assert (
                    c["queued_at_green_start"] == 3 and c["remaining_at_green_end"] == 2
                )
        events.append(event)
    assert [e["state"] for e in events] == ["clear", "queued", "congested", "offline"]
    assert datetime.fromisoformat(events[3]["observed_at"]) > datetime.fromisoformat(
        events[2]["observed_at"]
    )
    assert datetime.fromisoformat(add(s, 240)["observed_at"]) > datetime.fromisoformat(
        events[3]["observed_at"]
    )


@pytest.mark.parametrize(
    "reason",
    [
        "camera_not_responding",
        "rate_limited",
        "poll_timeout",
        "stream_open_failed",
        "frame_timeout",
        "segment_ended",
        "stopped",
    ],
)
def test_offline(camera, reason):
    state = QueueState()
    event = build_event(camera, "live", state.offline(cycle(1).green_end), reason)
    assert event["reason"] == reason and event["source"] == "live"
    assert event["cycle_length_s"] is event["snapshot_url"] is None
    assert event["cycles"] == [] and event["consecutive_uncleared"] == 0


@pytest.mark.parametrize("error", [True, False])
def test_kafka_failure_only_logs(camera, caplog, error):
    producer = Mock()
    if error:
        producer.produce.side_effect = BufferError()
    else:
        producer.flush.return_value = 1
    with caplog.at_level(logging.ERROR):
        Publisher(producer).publish(build_event(camera, "replay", add(QueueState(), 0)))
    assert "T000123" in caplog.text
    if not error:
        assert 0 < producer.flush.call_args.args[0] <= 5
