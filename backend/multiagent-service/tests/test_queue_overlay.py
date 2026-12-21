import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, Mock

import pytest

from scripts.check_cctv_approach import describe
from src.agents.queue_event import QueueEvent
from src.agents.queue_overlay import (
    QueueAwareWeightProvider,
    match_approaches,
    run_periodic_queue_expiry,
)
from tests.queue_samples import NOW, event, network


@pytest.fixture
def graph():
    return network(
        {
            1: (25.0, 121.499),
            2: (25.0, 121.5, True),
            3: (25.0, 121.501),
            4: (24.999, 121.5001),
            5: (25.0002, 121.5),
            6: (24.9998, 121.499),
        },
        {11: (1, 2, 36), 12: (3, 2, 36), 13: (4, 2, 36), 14: (6, 2, 40), 15: (2, 3, 36), 16: (1, 5, 36)},
    )


def test_signal_first_multiple_incoming_and_calibration_tool(graph):
    # Node 5 is right here but node 2 is signalized and within 60 m.
    nid, entries = match_approaches(graph, 25.0002, 121.5, 90)
    assert nid == 2 and set(entries) == {11, 14}
    assert entries[11] == pytest.approx(90, abs=0.01)
    lines = list(
        describe(
            graph,
            {
                "camera_id": "T000123",
                "intersection": {"lat": 25.0002, "lng": 121.5},
                "approach_bearing_deg": 90,
            },
        )
    )
    assert "node=2" in lines[0] and "T000123" in lines[0]
    assert len(lines) == 3
    for eid, line in zip(entries, lines[1:], strict=True):
        assert f"edge={eid}" in line and f"Road {eid}" in line
        assert "bearing=" in line and "121.499" in line and "121.500" in line
    graph.nodes[2].has_signal = False
    nid, entries = match_approaches(graph, 25.0002, 121.5, 90)
    assert nid == 5 and set(entries) == {16}


def test_bearing_wraparound_wrong_direction_and_radius(graph):
    assert set(match_approaches(graph, 25, 121.5, 10)[1]) == {13}
    assert set(match_approaches(graph, 25, 121.5, 270)[1]) == {12}
    assert match_approaches(graph, 25, 121.5, 180) == (2, {})
    assert match_approaches(graph, 25.01, 121.5, 90) == (None, {})
    assert match_approaches(graph, 25.0006, 121.5, 90)[0] == 5


@pytest.fixture
def provider(graph):
    return QueueAwareWeightProvider(Mock(), graph, clock=lambda: NOW)


def send(provider, *args, **kwargs):
    return provider.handle_event(QueueEvent.model_validate(event(*args, **kwargs)))


@pytest.mark.parametrize("seconds,delay", [(100, 100), (None, 120)])
def test_first_congested_uses_base_once_and_releases(provider, graph, seconds, delay):
    send(provider, seconds=seconds)
    assert graph.get_weight(11) == pytest.approx(0.01 + delay / 3600)
    assert graph.get_weight(14) == pytest.approx((40 + delay) / 3600)
    assert graph.get_weight(12) == 0.01
    send(provider, seconds=seconds, at=NOW + timedelta(seconds=1))
    assert graph.get_weight(11) == pytest.approx(0.01 + delay / 3600)
    send(provider, state="clear", queued=1, at=NOW + timedelta(seconds=2))
    assert graph.get_weight(11) == 0.01
    assert provider.snapshot().edges[11].winner_id is None
    assert provider.snapshot().cameras["A"].state == "clear"


@pytest.mark.parametrize(
    "state,queued,remaining,cycle,level,seconds",
    [
        ("clear", 0, 0, 120, "light", 0),
        ("clear", 1, 0, None, "light", 0),
        ("clear", 1, 1, 120, "moderate", 30),  # model clear, but not actually empty
        ("clear", 2, 0, 120, "moderate", 30),
        ("clear", 7, 0, 88, "moderate", 22),
        ("clear", 8, 0, 120, "heavy", 120),
        ("queued", 1, 1, None, "moderate", 30),
        ("queued", 1, 0, 120, "moderate", 30),  # classifier not clear, even with zero residual
        ("queued", 7, 2, 120, "moderate", 30),
        ("queued", 8, 1, None, "heavy", 120),
        ("congested", 1, 1, 88, "heavy", 88),
        ("offline", 0, 0, None, None, 0),
    ],
)
def test_traffic_tiers_do_not_change_wire_state(
    provider, graph, state, queued, remaining, cycle, level, seconds
):
    payload = event(state=state, seconds=cycle, queued=queued, remaining=remaining)
    provider.handle_event(QueueEvent.model_validate(payload))
    camera = provider.snapshot().cameras["A"]
    assert camera.model_dump(mode="json") == payload
    assert camera.traffic_level == level
    assert graph.get_weight(11) * 3600 == pytest.approx(36 + seconds)
    assert graph.get_weight(12) == 0.01  # opposite direction
    assert provider.snapshot().edges[11].winner_id == ("A" if seconds else None)


def test_new_cycle_replaces_delay_even_when_clear_state_does_not_change(provider, graph):
    for i, (queued, delay) in enumerate([(9, 120), (4, 30), (0, 0)]):
        send(provider, state="clear", queued=queued, at=NOW + timedelta(seconds=i))
        assert graph.get_weight(11) * 3600 == pytest.approx(36 + delay)


def test_shared_edge_max_is_a_duration_not_a_tier(provider, graph):
    send(provider, "A", seconds=50)
    send(provider, "B", state="clear", queued=2, seconds=220)
    assert provider.snapshot().edges[11].winner_id == "B"
    assert graph.get_weight(11) * 3600 == pytest.approx(36 + 55)
    send(provider, "B", state="offline", at=NOW + timedelta(seconds=1))
    assert provider.snapshot().edges[11].winner_id == "A"
    assert graph.get_weight(11) * 3600 == pytest.approx(36 + 50)


def test_first_queued_adds_quarter_cycle_and_no_match_cached(graph, provider, caplog, monkeypatch):
    send(provider, state="queued")
    assert graph.get_weight(11) * 3600 == pytest.approx(36 + 30)
    send(provider, "unmatched", approach_bearing_deg=180)
    assert "unmatched" in caplog.text
    assert "unmatched" not in provider.snapshot().cameras
    monkeypatch.setattr("src.agents.queue_overlay.match_approaches", Mock(side_effect=AssertionError))
    send(provider, "unmatched", at=NOW + timedelta(seconds=1), approach_bearing_deg=180)
    send(provider, at=NOW + timedelta(seconds=1))
    assert provider.snapshot().edges[11].camera_ids == ("A",)


@pytest.mark.parametrize("withdraw", ["clear", "offline", "stale"])
def test_shared_max_winner_leaves_next_delay(graph, provider, withdraw):
    send(provider, "B", seconds=90)
    send(provider, "A", seconds=120, at=NOW - timedelta(seconds=180))
    assert graph.get_weight(11) == pytest.approx(0.01 + 120 / 3600)
    assert provider.snapshot().edges[11].winner_id == "A"
    if withdraw == "stale":
        provider.expire_stale(NOW + timedelta(seconds=121))
    else:
        send(provider, "A", withdraw, queued=0, at=NOW - timedelta(seconds=45))
    snap = provider.snapshot()
    assert snap.edges[11].winner_id == "B"
    assert graph.get_weight(11) == pytest.approx(0.01 + 90 / 3600)
    if withdraw != "clear":
        assert snap.cameras["A"].traffic_level is None
        assert not snap.cameras["A"].cycles
        assert snap.cameras["A"].consecutive_uncleared == 0
        assert snap.cameras["A"].snapshot_url is None
    provider.expire_stale(NOW + timedelta(seconds=301))
    assert graph.get_weight(11) == 0.01
    if withdraw == "offline":
        assert provider.snapshot().cameras["A"].state == "offline"


def test_ties_use_lexical_id_and_unrounded_delay(provider, graph):
    send(provider, "B", seconds=90.001)
    send(provider, "A", seconds=90.001)
    assert provider.snapshot().edges[11].winner_id == "A"
    send(provider, "C", seconds=90.002)
    assert provider.snapshot().edges[11].winner_id == "C"
    assert graph.get_weight(11) == pytest.approx(0.01 + 90.002 / 3600)


def test_expires_by_observation_time_inclusive_boundary(provider, graph):
    oldest = NOW - timedelta(seconds=300)
    send(provider, at=oldest - timedelta(microseconds=1))
    assert not provider.snapshot().edges
    send(provider, at=oldest)
    send(provider, state="clear", at=oldest)
    provider.expire_stale(NOW)
    assert provider.snapshot().cameras["A"].state == "congested"
    provider.expire_stale(NOW + timedelta(microseconds=1))
    send(provider, at=oldest)
    cam = provider.snapshot().cameras["A"]
    assert cam.state == "stale" and cam.observed_at == oldest.isoformat()
    assert graph.get_weight(11) == 0.01


def test_offline_tombstone_rejects_old_or_duplicate(provider, graph):
    send(provider, at=NOW - timedelta(seconds=60))
    send(provider, state="offline", at=NOW - timedelta(seconds=45))
    send(provider, at=NOW - timedelta(seconds=46))
    send(provider, at=NOW - timedelta(seconds=45))
    assert graph.get_weight(11) == 0.01
    assert provider.snapshot().cameras["A"].state == "offline"
    send(provider, at=NOW)
    assert provider.snapshot().cameras["A"].state == "congested"


def test_future_timestamp_cannot_pin_weight_or_block_real_offline(provider, graph, caplog):
    send(provider, at=NOW - timedelta(seconds=60))
    send(provider, at=NOW + timedelta(days=1), seconds=600)
    assert graph.get_weight(11) == pytest.approx(0.01 + 120 / 3600)
    assert "observed_at" in caplog.text and "A" in caplog.text
    send(provider, state="offline", at=NOW)
    assert provider.snapshot().cameras["A"].state == "offline"
    assert graph.get_weight(11) == 0.01


def test_small_clock_skew_is_tolerated_but_excess_skew_never_maps(provider):
    send(provider, at=NOW + timedelta(seconds=5, microseconds=1))
    assert not provider.snapshot().edges
    send(provider, at=NOW + timedelta(seconds=5))
    assert provider.snapshot().cameras["A"].state == "congested"


@pytest.mark.asyncio
async def test_vd_rebuild_and_apply_refresh_base(provider, graph):
    inner = provider.inner
    inner.rebuild = AsyncMock()
    inner.apply_to_graph.side_effect = lambda g: [g.update_weight(eid, 0.012) for eid in g.edges]
    inner.get_speed.return_value = (30.0, "vd_spatial")
    assert provider.get_speed(graph.edges[11]) == (30.0, "vd_spatial")
    inner.get_speed.assert_called_once_with(graph.edges[11])
    send(provider)
    previous = provider.snapshot()
    await provider.rebuild("factory")
    inner.rebuild.assert_awaited_once_with("factory")
    provider.apply_to_graph(graph)
    assert graph.get_weight(11) == pytest.approx(0.012 + 120 / 3600)
    assert provider.snapshot().edges[11].base_hours == 0.012
    assert previous.edges[11].base_hours == 0.01
    send(provider, state="clear", queued=1, at=NOW + timedelta(seconds=1))
    assert graph.get_weight(11) == 0.012


def test_snapshot_isolated_including_zero_and_nested_cycles(provider):
    send(provider, "B", state="clear", queued=1)
    body = event(state="queued")
    provider.handle_event(QueueEvent.model_validate(body))
    snap = provider.snapshot()
    body["cycles"].clear()
    send(provider, at=NOW + timedelta(seconds=1))
    assert snap.edges[11].penalty_hours * 3600 == pytest.approx(30)
    assert snap.cameras["B"].traffic_level == "light"
    assert snap.cameras["A"].state == "queued"
    assert snap.cameras["A"].cycles[0].queued_at_green_start == 3
    with pytest.raises(TypeError):
        snap.edges[11] = None
    with pytest.raises(ValueError):
        snap.cameras["A"].cycles[0].uncleared = False


def test_tuning(monkeypatch, graph):
    monkeypatch.setenv("QUEUE_STALE_S", "40")
    monkeypatch.setenv("QUEUE_PENALTY_CYCLES", "1.5")
    monkeypatch.setenv("QUEUE_DEFAULT_CYCLE_S", "80")
    provider = QueueAwareWeightProvider(Mock(), graph, clock=lambda: NOW)
    send(provider, seconds=None)
    assert graph.get_weight(11) == pytest.approx(0.01 + 120 / 3600)
    provider.expire_stale(NOW + timedelta(seconds=41))
    assert graph.get_weight(11) == 0.01
    send(provider, state="queued", seconds=None, at=NOW + timedelta(seconds=1))
    assert graph.get_weight(11) == pytest.approx(0.01 + 30 / 3600)


@pytest.mark.asyncio
async def test_periodic_expiry_survives_failure(monkeypatch, caplog):
    provider = Mock()
    provider.expire_stale.side_effect = [RuntimeError("transient"), None]
    sleep = AsyncMock(side_effect=[None, None, asyncio.CancelledError()])
    monkeypatch.setattr(asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await run_periodic_queue_expiry(provider)
    assert provider.expire_stale.call_count == 2
    assert "transient" in caplog.text
    sleep.assert_awaited_with(30)


@pytest.mark.parametrize("state", ["congested", "offline"])
def test_corrected_direction_moves_the_delay_without_a_restart(provider, graph, state):
    send(provider)
    send(provider, "B", seconds=90)
    assert graph.get_weight(11) == pytest.approx(0.01 + 120 / 3600)
    send(provider, state=state, at=NOW + timedelta(seconds=1), approach_bearing_deg=270)
    snap = provider.snapshot()
    # B still watches the original approach; A no longer does.
    assert snap.edges[11].camera_ids == ("B",)
    assert graph.get_weight(11) == pytest.approx(0.01 + 90 / 3600)
    assert snap.edges[12].camera_ids == ("A",)
    assert graph.get_weight(12) == pytest.approx(0.01 + (120 if state == "congested" else 0) / 3600)


def test_corrected_position_releases_the_old_approach(provider, graph):
    send(provider)
    send(provider, at=NOW + timedelta(seconds=1), latitude=25.01)
    snap = provider.snapshot()
    assert graph.get_weight(11) == 0.01 and graph.get_weight(14) == pytest.approx(40 / 3600)
    assert "A" not in snap.cameras
    provider.expire_stale(NOW + timedelta(seconds=302))
    # Back in range: the untouched base is not mistaken for a delayed weight.
    send(provider, at=NOW + timedelta(seconds=2))
    assert graph.get_weight(11) == pytest.approx(0.01 + 120 / 3600)
