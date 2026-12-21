"""Exercise the public plan, not just the geometric nearest-point calculation."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.agents import routing
from src.agents.queue_event import QueueEvent
from src.agents.queue_overlay import QueueAwareWeightProvider
from src.road_rules.policy import TurnIndex
from tests.queue_samples import NOW, event, network

A, B, C = (25, 121.498), (25, 121.5), (25, 121.502)
P, Q = (25, 121.499), (25, 121.501)


@pytest.fixture
def session(monkeypatch):
    db = MagicMock()
    db.execute = AsyncMock(return_value=MagicMock())
    db.execute.return_value.scalars.return_value.all.return_value = []
    monkeypatch.setattr(routing, "_parking_for_destination", AsyncMock(return_value=([], "unavailable")))
    monkeypatch.setattr(routing, "SIGNAL_PENALTY_HR", 20 / 3600)
    return db


def street(extra=None):
    g = network({1: A, 2: (*B, True), 3: C, 4: (25.001, 121.501)},
                {10: (1, 2, 40), 20: (2, 3, 60), **(extra or {})})
    g.index_roads({})
    return g


async def plan(db, g, start=P, end=Q, provider=None, k=3):
    return await routing.plan_optimal_route(db, g, provider, *start, *end, k=k)


def queued(g, lon=B[1], *, name="A", queued=3):
    provider = QueueAwareWeightProvider(MagicMock(), g, clock=lambda: NOW)
    provider.handle_event(QueueEvent.model_validate(event(
        camera=name, state="clear", queued=queued, longitude=lon,
    )))
    return provider


@pytest.mark.asyncio
async def test_partial_ends_charge_only_the_stop_line_reached_and_expose_real_anchors(session):
    g = street()
    provider = queued(g)
    provider.handle_event(QueueEvent.model_validate(event(camera="B", longitude=C[1])))
    before = {n: tuple(adj) for n, adj in g.adjacency.items()}
    result = await plan(session, g, provider=provider)
    item = result["routes"][0]
    assert item["path"] == [1, 2, 3] and item["edges"] == [10, 20]
    assert item["coordinates"] == [list(A), list(B), list(C)]
    assert item["polyline"] == [list(P), list(B), list(Q)]
    assert item["time_breakdown"] == {
        "driving_seconds": 50, "signal_count": 1, "signal_seconds": 20, "queue_seconds": 30,
    }
    assert item["estimated_time_min"] == 1.67
    assert item["distance_km"] == 0.1
    camera, = item["queue_cameras"]
    assert camera["approach_edge_id"] == 10
    assert camera["approach_coordinates"] == [list(P), list(B)]
    assert camera["penalty_seconds"] == 30
    base = result["queue_baseline"]
    assert not base["rerouted"] and base["estimated_time_min_without_queue"] == 1.17
    for key in ("polyline", "coordinates", "queue_cameras", "edges", "estimated_time_min"):
        assert base[key] == item[key]
    assert {n: tuple(adj) for n, adj in g.adjacency.items()} == before
    assert set(g.edges) == {10, 20} and len(g.nodes) == 4 and not g.actual_ids
    assert set(provider.snapshot().edges) == {10, 20}
    # A subsequent request starts on the actual signal; no wait at the start.
    second = (await plan(session, g, B, Q, provider))["routes"][0]
    assert second["edges"] == [20] and second["estimated_time_min"] == 0.5
    assert second["queue_cameras"] == []


@pytest.mark.asyncio
async def test_first_and_last_fragments_still_trigger_turn_bans_in_all_searches(session, monkeypatch):
    g = street({30: (2, 4, 50), 40: (4, 3, 50), 21: (3, 2, 60)})
    g.turns = TurnIndex([(10, 20)])
    provider = queued(g)
    monkeypatch.setattr(routing, "DEFAULT_MIN_PADDING_KM", 0)
    monkeypatch.setattr(routing, "RETRY_MIN_PADDING_KM", 0)
    result = await plan(session, g, provider=provider)
    assert result["routes"] and result["queue_baseline"]
    for route in [*result["routes"], result["queue_baseline"]]:
        assert route["edges"] == [10, 30, 40, 21]
        assert g.turns.permits(route["edges"])
        assert route["polyline"][0] == list(P) and route["polyline"][-1] == list(Q)
    g.turns = TurnIndex([(10, 20)], closed=[30])
    assert (await plan(session, g, provider=provider))["routes"] == []


@pytest.mark.asyncio
async def test_oneway_direct_does_not_charge_a_downstream_queue_or_allow_reverse(session):
    g = street()
    provider = queued(g)
    end = (25, 121.4995)
    route = await plan(session, g, P, end, provider)
    item = route["routes"][0]
    assert item["edges"] == [10] and item["path"] == [1, 2]
    assert item["polyline"] == [list(P), list(end)]
    assert item["estimated_time_min"] == 0.17 and item["distance_km"] == 0.025
    assert item["queue_cameras"] == [] and route["queue_baseline"] is None
    assert "no path" in (await plan(session, g, end, P, provider))["error"]
    same = (await plan(session, g, P, P, provider))["routes"][0]
    assert same["estimated_time_min"] == 0 and same["edges"] == []
    assert same["polyline"] == [list(P)]
    assert all(n >= 0 for n in same["path"])


@pytest.mark.asyncio
async def test_oneway_backwards_requires_the_legal_loop_with_one_real_stop(session):
    g = street({30: (3, 1, 80)})
    # Keep the closing road geometrically distinct from the main street.
    g.index_roads({30: [C, (25.001, 121.5), A]})
    provider = queued(g)
    route = await plan(session, g, (25, 121.4995), P, provider)
    item = route["routes"][0]
    assert item["edges"] == [10, 20, 30, 10]
    assert item["time_breakdown"] == {
        "driving_seconds": 170, "signal_count": 1, "signal_seconds": 20, "queue_seconds": 30,
    }
    assert len(item["queue_cameras"]) == 1
    g.turns = TurnIndex([(30, 10)])
    assert (await plan(session, g, (25, 121.4995), P, provider))["routes"] == []


@pytest.mark.asyncio
async def test_bidirectional_and_duplicate_geometry_respect_identity_and_schedule(session):
    g = street({11: (2, 1, 30)})
    reverse = await plan(session, g, (25, 121.4995), P)
    assert reverse["routes"][0]["edges"] == [11]
    assert reverse["routes"][0]["time_breakdown"]["driving_seconds"] == 7.5
    g.turns = TurnIndex(closed=[11])
    assert not (await plan(session, g, (25, 121.4995), P))["routes"]
    # Same coordinates but another structure: never jump between their nodes.
    h = network({1: A, 2: B, 3: A, 4: B, 5: C},
                {1: (1, 2, 15), 2: (4, 3, 5), 3: (4, 5, 15)})
    h.index_roads({})
    assert not (await plan(session, h))["routes"]


@pytest.mark.asyncio
async def test_curved_geometry_beats_degree_and_camera_is_clipped_to_actual_travel(session):
    g = street()
    # Source and target are on the same latitude; the road makes a bend.
    bend = (25.001, 121.499)
    first, last = (25.0005, 121.4985), (25.0005, 121.4995)
    g.index_roads({10: [B, bend, A]})
    def camera(point, address):
        return SimpleNamespace(nearest_edge_id=10, latitude=point[0], longitude=point[1],
                               direction="E", speed_limit=50, address=address)
    session.execute.return_value.scalars.return_value.all.return_value = [
        camera(A, "before"), camera(bend, "travelled"), camera(B, "beyond"),
    ]
    item = (await plan(session, g, first, last))["routes"][0]
    assert item["edges"] == [10] and item["distance_km"] == 0.05
    assert item["polyline"][0] == pytest.approx(first)
    assert item["polyline"][1] == list(bend)
    assert item["polyline"][2] == pytest.approx(last)
    assert [cam["address"] for cam in item["speed_cameras"]] == ["travelled"]


@pytest.mark.asyncio
async def test_far_or_no_open_road_returns_error_not_an_unrelated_intersection(session):
    g = street()
    assert "outside" in (await plan(session, g, start=(0, 0)))["error"]
    g.turns = TurnIndex(closed=[10, 20])
    assert not (await plan(session, g))["routes"]


@pytest.mark.asyncio
async def test_queue_winner_and_signal_each_count_twice_on_a_forced_revisit(session):
    g = network({1: (25, 121.496), 2: A, 3: (*B, True), 4: C, 5: (25.001, 121.499)},
                {1: (1, 2, 5), 2: (2, 3, 5), 3: (3, 4, 5), 4: (3, 5, 5), 5: (5, 2, 5)})
    g.index_roads({})
    g.turns = TurnIndex([(1, 2, 3)])
    provider = queued(g)
    provider.handle_event(QueueEvent.model_validate(event(camera="B", state="queued")))
    out = await plan(session, g, (25, 121.497), Q, provider)
    item = out["routes"][0]
    assert item["edges"] == [1, 2, 4, 5, 2, 3]
    assert item["time_breakdown"] == {
        "driving_seconds": 25, "signal_count": 2, "signal_seconds": 40, "queue_seconds": 60,
    }
    assert item["queue_delay_min"] == 1
    assert [cam["penalty_seconds"] for cam in item["queue_cameras"]] == [60, 0]
    assert out["queue_baseline"]["estimated_time_min_without_queue"] == 1.08


@pytest.mark.asyncio
async def test_no_cross_request_leak_when_a_new_minute_closes_the_approach(session):
    g = street()
    provider = queued(g)
    g.policy = MagicMock()
    g.policy.at.side_effect = [TurnIndex(), TurnIndex([(10, 20)])]
    first = await plan(session, g, provider=provider)
    assert first["routes"] and first["queue_baseline"]
    second = await plan(session, g, provider=provider)
    assert "no path" in second["error"]
    assert g.policy.at.call_count == 2 and g.turns is None


def test_queue_direction_uses_last_segment_not_the_chord_of_a_curved_road():
    from src.agents.queue_overlay import match_approaches

    g = street()
    g.index_roads({10: [A, (24.9998, 121.5), B, B]})
    assert set(match_approaches(g, *B, 0)[1]) == {10}
    assert not match_approaches(g, *B, 90)[1]


@pytest.mark.asyncio
async def test_top_k_penalises_the_real_road_not_just_a_direct_fragment(session):
    g = network({1: A, 2: B}, {10: (1, 2, 100), 11: (2, 1, 100)})
    g.index_roads({})
    result = await plan(session, g, (25, 121.4981), (25, 121.4999), k=3)
    # A negative-ID-only penalty used to suggest two immediate U-turns on
    # the very same street, including one past the destination and back.
    assert [r["edges"] for r in result["routes"]] == [[10]]
    assert result["routes"][0]["time_breakdown"]["driving_seconds"] == 90
