"""A* must compare the unrounded original and chosen routes before yielding."""

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.agents import routing
from src.agents.queue_event import QueueEvent
from src.agents.queue_overlay import QueueAwareWeightProvider
from tests.queue_samples import NOW, event, network

ORIGIN = (25.0, 121.499)
DEST = (25.0, 121.501)
SIGNAL = (25.0, 121.5)
MIDPOINT = (25.0001, 121.4995)


@pytest.fixture
def setup(monkeypatch):
    monkeypatch.setattr(routing, "SIGNAL_PENALTY_HR", 20 / 3600)
    # Base path via the light: 20 + 20 signal + 20 = 60 s. Detour: 110 s.
    graph = network(
        {1: ORIGIN, 2: (*SIGNAL, True), 3: (25.001, 121.5), 4: DEST},
        {10: (1, 2, 20), 20: (2, 4, 20), 30: (1, 3, 55), 40: (3, 4, 55)},
    )
    provider = QueueAwareWeightProvider(MagicMock(), graph, clock=lambda: NOW)
    session = MagicMock()
    session.execute = AsyncMock(return_value=MagicMock())
    session.execute.return_value.scalars.return_value.all.return_value = []
    monkeypatch.setattr(routing, "_parking_for_destination", AsyncMock(return_value=([], "unavailable")))
    monkeypatch.setattr(
        routing,
        "load_edge_geometries",
        AsyncMock(
            return_value={
                10: [SIGNAL, MIDPOINT, ORIGIN],  # stored in reverse
            }
        ),
    )
    return session, graph, provider


def apply(provider, *args, **kwargs):
    provider.handle_event(QueueEvent.model_validate(event(*args, **kwargs)))


async def plan(setup, k=2):
    return await routing.plan_optimal_route(*setup, *ORIGIN, *DEST, k=k)


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", [None, object()])
async def test_no_subscription_defaults(setup, provider):
    result = await plan((*setup[:2], provider))
    assert result["queue_baseline"] is None
    route = result["routes"][0]
    assert route["estimated_time_min"] == 1.0
    assert route["queue_delay_min"] == 0 and route["queue_cameras"] == []
    assert route["time_breakdown"] == {
        "driving_seconds": 40, "signal_count": 1, "signal_seconds": 20, "queue_seconds": 0,
    }


@pytest.mark.asyncio
async def test_eight_interior_lights_match_astar_and_eta_even_when_endpoints_have_signals(setup):
    session, _, _ = setup
    nodes = {i: (25, ORIGIN[1] + (DEST[1] - ORIGIN[1]) * i / 9, True) for i in range(10)}
    # Close the one-way loop so endpoint degree equals that of the interior
    # nodes. Otherwise intersection-first snapping skips the dead ends.
    links = {i: (i, i + 1, 197.3 / 9) for i in range(9)}
    graph = network(nodes, {**links, 9: (9, 0, 60)})
    provider = QueueAwareWeightProvider(MagicMock(), graph, clock=lambda: NOW)
    for delay, eta in [(0, 5.96), (30, 6.46)]:
        if delay:
            apply(provider, state="clear", queued=2, longitude=nodes[4][1])
        route = (await plan((session, graph, provider)))["routes"][0]
        assert route["path"] == list(range(10))
        assert route["time_breakdown"] == {
            "driving_seconds": 197.3, "signal_count": 8, "signal_seconds": 160, "queue_seconds": delay,
        }
        assert routing.astar(graph, 0, 9)[2] * 3600 == pytest.approx(197.3 + 160 + delay)
        assert route["estimated_time_min"] == eta


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["clear", "queued"])
async def test_moderate_traffic_charges_same_quarter_cycle_in_eta_and_baseline(setup, state):
    apply(setup[2], state=state, queued=3, seconds=None)
    result = await plan(setup, k=1)
    chosen = result["routes"][0]
    assert chosen["edges"] == [10, 20] and chosen["estimated_time_min"] == 1.5
    assert chosen["time_breakdown"] == {
        "driving_seconds": 40, "signal_count": 1, "signal_seconds": 20, "queue_seconds": 30,
    }
    assert chosen["queue_cameras"][0]["traffic_level"] == "moderate"
    assert chosen["queue_cameras"][0]["penalty_min"] == chosen["queue_delay_min"] == 0.5
    base = result["queue_baseline"]
    assert base["queue_cameras"] == chosen["queue_cameras"] and not base["rerouted"]
    assert base["estimated_time_min_without_queue"] == 1
    assert base["estimated_time_min"] == chosen["estimated_time_min"]


@pytest.mark.asyncio
@pytest.mark.parametrize("queued,level,delay", [(7, "moderate", 30), (8, "heavy", 120)])
async def test_cleared_traffic_can_reroute_without_charging_the_bypass(setup, queued, level, delay):
    _, graph, provider = setup
    graph.update_weight(40, 25 / 3600)  # 80 s detour, slower than the unaffected 60 s path
    assert routing.astar(graph, 1, 4)[1] == [10, 20]
    apply(provider, state="clear", queued=queued)
    assert routing.astar(graph, 1, 4)[1] == [30, 40]
    result = await plan(setup, k=1)
    chosen = result["routes"][0]
    assert chosen["edges"] == [30, 40] and chosen["estimated_time_min"] == 1.33
    assert chosen["time_breakdown"] == {
        "driving_seconds": 80, "signal_count": 0, "signal_seconds": 0, "queue_seconds": 0,
    }
    assert chosen["queue_cameras"] == [] and chosen["queue_delay_min"] == 0
    base = result["queue_baseline"]
    assert base["rerouted"] and base["estimated_time_min"] == 1 + delay / 60
    assert base["queue_cameras"][0]["traffic_level"] == level
    assert base["queue_cameras"][0]["penalty_min"] == delay / 60


@pytest.mark.asyncio
async def test_same_edge_delay_once_order_geometry_and_no_graph_mutation(setup):
    _, graph, provider = setup
    for cid in ("B", "A"):
        apply(provider, cid)
    apply(provider, "D", "clear", queued=1, longitude=DEST[1])
    apply(provider, "C", "queued", longitude=DEST[1])
    before = {eid: graph.get_weight(eid) for eid in graph.edges}
    result = await plan(setup)
    assert before == {eid: graph.get_weight(eid) for eid in graph.edges}
    chosen, original = result["routes"]
    assert chosen["edges"] == [30, 40] and chosen["queue_cameras"] == []
    assert chosen["queue_delay_min"] == 0 and chosen["estimated_time_min"] == 1.83
    assert original["edges"] == [10, 20]
    assert original["estimated_time_min"] == 3.5 and original["queue_delay_min"] == 2.5
    assert original["time_breakdown"] == {
        "driving_seconds": 40, "signal_count": 1, "signal_seconds": 20, "queue_seconds": 150,
    }
    cameras = original["queue_cameras"]
    assert [c["camera_id"] for c in cameras] == list("ABCD")
    assert [c["penalty_min"] for c in cameras] == [2, 0, 0.5, 0]
    assert [c["penalty_seconds"] for c in cameras] == [120, 0, 30, 0]
    assert [c["approach_edge_id"] for c in cameras] == [10, 10, 20, 20]
    assert [c["traffic_level"] for c in cameras] == ["heavy", "heavy", "moderate", "light"]
    assert [c["state"] for c in cameras] == ["congested", "congested", "queued", "clear"]
    assert cameras[0]["approach_coordinates"] == list(map(list, [ORIGIN, MIDPOINT, SIGNAL]))
    assert cameras[-1]["approach_coordinates"] == list(map(list, [SIGNAL, DEST]))
    assert cameras[0]["cycles"] == event()["cycles"]
    assert result["queue_baseline"]["queue_cameras"] == cameras[:3]


@pytest.mark.asyncio
async def test_one_camera_can_win_only_on_the_bypassed_approach(setup):
    session, _, _ = setup
    start, end = (25.0, 121.498), (25.0, 121.5)
    graph = network(
        {1: start, 2: (25, 121.499), 3: (24.9995, 121.499), 4: end},
        {10: (1, 2, 20), 20: (2, 4, 20), 30: (1, 3, 25), 40: (3, 4, 25)},
    )
    provider = QueueAwareWeightProvider(MagicMock(), graph, clock=lambda: NOW)
    apply(provider, "A", "clear", queued=3)
    apply(provider, "B", "clear", queued=8, approach_bearing_deg=40)
    apply(provider, "C", "clear", queued=8, longitude=121.499)
    result = await routing.plan_optimal_route(session, graph, provider, *start, *end, k=1)
    chosen, base = result["routes"][0], result["queue_baseline"]
    assert chosen["edges"] == [30, 40] and base["edges"] == [10, 20] and base["rerouted"]

    def charges(route):
        return [(c["camera_id"], c["approach_edge_id"], c["penalty_seconds"]) for c in route["queue_cameras"]]

    assert charges(chosen) == [("A", 40, 0), ("B", 40, 120)]
    assert charges(base) == [("C", 10, 120), ("A", 20, 30)]


@pytest.mark.asyncio
async def test_baseline_still_has_shapes_and_camera_when_fully_bypassed(setup):
    apply(setup[2])
    result = await plan(setup, k=1)
    assert result["routes"][0]["queue_cameras"] == []
    assert routing.load_edge_geometries.await_args.args[1] == {10, 20, 30, 40}
    base = result["queue_baseline"]
    assert base["edges"] == [10, 20]
    assert base["coordinates"] == list(map(list, [ORIGIN, SIGNAL, DEST]))
    assert base["polyline"] == list(map(list, [ORIGIN, MIDPOINT, SIGNAL, DEST]))
    assert base["estimated_time_min_without_queue"] == 1
    assert base["estimated_time_min"] == 3 and base["rerouted"] is True
    assert base["queue_cameras"][0]["camera_id"] == "A"
    assert base["queue_cameras"][0]["approach_coordinates"] == base["polyline"][:3]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("delay", "rerouted", "first"),
    [
        (20, False, 10),
        (50.99, False, 30),
        (51, False, 30),
        (51.001, True, 30),
    ],
)
async def test_strict_one_second_threshold_uses_raw_costs(setup, delay, rerouted, first):
    apply(setup[2], seconds=delay)
    result = await plan(setup)
    assert result["routes"][0]["edges"][0] == first
    base = result["queue_baseline"]
    assert base["rerouted"] is rerouted
    if first == 10:
        assert base["estimated_time_min"] == result["routes"][0]["estimated_time_min"]


@pytest.mark.asyncio
@pytest.mark.parametrize("cycle,seconds,minutes", [(94, 23.5, 0.39), (1, 0.25, 0.0)])
async def test_camera_contribution_is_not_derived_from_rounded_minutes(setup, cycle, seconds, minutes):
    apply(setup[2], state="clear", queued=3, seconds=cycle)
    result = await plan(setup)
    route = result["routes"][0]
    camera = route["queue_cameras"][0]
    assert camera["penalty_min"] == route["queue_delay_min"] == minutes
    assert camera["penalty_seconds"] == route["time_breakdown"]["queue_seconds"] == seconds
    assert result["queue_baseline"]["queue_cameras"] == [camera]


@pytest.mark.asyncio
async def test_penalties_added_before_rounding(setup):
    apply(setup[2], "A", seconds=1.46)
    apply(setup[2], "B", seconds=1.46, longitude=DEST[1])
    route = (await plan(setup))["routes"][0]
    assert [c["penalty_min"] for c in route["queue_cameras"]] == [0.02, 0.02]
    assert route["queue_delay_min"] == 0.05
    assert route["time_breakdown"]["queue_seconds"] == 2.92
    assert route["time_breakdown"]["driving_seconds"] == 40


@pytest.mark.asyncio
async def test_unaffected_original_has_no_comparison(setup):
    apply(setup[2], latitude=25.001, approach_bearing_deg=45)
    result = await plan(setup)
    assert result["routes"][0]["edges"] == [10, 20] and result["queue_baseline"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["offline", "stale"])
async def test_inactive_cameras_remain_visible_without_penalty(setup, state):
    provider = setup[2]
    apply(provider, at=NOW - timedelta(seconds=3))
    if state == "offline":
        apply(provider, state="offline")
    else:
        provider.expire_stale(NOW + timedelta(seconds=301))
    result = await plan(setup)
    camera = result["routes"][0]["queue_cameras"][0]
    assert camera["state"] == state and camera["penalty_min"] == camera["consecutive_uncleared"] == 0
    assert (
        camera["observed_at"] == (NOW if state == "offline" else NOW - timedelta(seconds=3)).isoformat()
    )
    assert camera["cycles"] == [] and camera["snapshot_url"] is None
    assert camera["traffic_level"] is None
    assert result["queue_baseline"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("prior", ["queued", "congested"])
async def test_first_await_can_change_graph_but_not_response(setup, prior):
    session, graph, provider = setup
    apply(provider, state=prior)
    expected = await plan(setup)
    entered = asyncio.Event()
    resume = asyncio.Event()

    async def load(*_):
        entered.set()
        await resume.wait()
        return session.execute.return_value

    session.execute.side_effect = load
    request = asyncio.create_task(plan(setup))
    await asyncio.wait_for(entered.wait(), timeout=2)
    apply(provider, state="congested" if prior == "queued" else "offline", at=NOW + timedelta(seconds=1))
    provider.inner.apply_to_graph.side_effect = lambda g: [g.update_weight(e, 0.1) for e in g.edges]
    provider.apply_to_graph(graph)
    resume.set()
    assert await request == expected
    assert (await plan(setup)) != expected


@pytest.mark.asyncio
async def test_snapshot_before_search_and_baseline_uses_final_box(setup, monkeypatch):
    _, _, provider = setup
    apply(provider)
    order, searches = [], []
    snapshot = provider.snapshot
    top = routing.find_top_k_routes
    astar = routing.astar

    def snapshot_once():
        order.append("snapshot")
        return snapshot()

    def widen(*args, **kwargs):
        order.append("top")
        return [] if order.count("top") == 1 else top(*args, **kwargs)

    def capture(*args, **kwargs):
        searches.append((kwargs["search_box"], dict(kwargs.get("weight_overrides") or {})))
        return astar(*args, **kwargs)

    monkeypatch.setattr(provider, "snapshot", snapshot_once)
    monkeypatch.setattr(routing, "find_top_k_routes", widen)
    monkeypatch.setattr(routing, "astar", capture)
    await plan(setup, k=1)
    assert order == ["snapshot", "top", "top"]
    assert len(searches) == 2 and searches[0][0] is searches[-1][0]
    assert searches[-1][1] == {10: 20 / 3600}
