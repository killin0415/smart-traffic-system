"""Regression tests for the routing defects found in the 188a139 code review.

Each test pins one behaviour:
  - #03 RoadGraph.from_db drops edges a private car may not use (busway, ...)
  - #04 out-of-coverage / invalid coordinates return an explicit error
  - #05 route polyline follows the stored edge geometry, oriented per travel
  - #06 ranking + ETA use the same cost A* searched with (signal waits)
  - #13 the retry really widens the search (short trips with long detours)
  - #14 A* stays optimal when live speeds exceed the static max speed
"""

from __future__ import annotations

import heapq
import math
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.agents import routing
from src.agents.routing import (
    SIGNAL_PENALTY_HR,
    GraphEdge,
    GraphNode,
    RoadGraph,
    astar,
    build_route_polyline,
    find_top_k_routes,
    plan_optimal_route,
    route_cost_hours,
)


# ---------- helpers ----------


def _directed_graph(nodes, edges, weights, static_max_kmh=50):
    """One adjacency entry per edge (the production model)."""
    g = RoadGraph()
    for n in nodes:
        g.nodes[n.id] = n
        g.adjacency.setdefault(n.id, [])
        g.reverse_adjacency.setdefault(n.id, [])
    for e in edges:
        if e.source_lat_lng is None:
            s, t = g.nodes[e.source_node_id], g.nodes[e.target_node_id]
            e.source_lat_lng = (s.latitude, s.longitude)
            e.target_lat_lng = (t.latitude, t.longitude)
        g.edges[e.id] = e
        g.adjacency[e.source_node_id].append((e.target_node_id, e.id, 0.0))
        g.reverse_adjacency[e.target_node_id].append((e.source_node_id, e.id, 0.0))
    g.max_speed_kmh = static_max_kmh
    for eid, w in weights.items():
        g.update_weight(eid, w)
    return g


def _bidi(eid_fwd, eid_rev, a, b, length_km, road_name="Rd"):
    return [
        GraphEdge(id=eid_fwd, source_node_id=a, target_node_id=b,
                  road_name=road_name, length_km=length_km, max_speed_kmh=50),
        GraphEdge(id=eid_rev, source_node_id=b, target_node_id=a,
                  road_name=road_name, length_km=length_km, max_speed_kmh=50),
    ]


def _fake_session():
    session = MagicMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    result.all.return_value = []
    session.execute = AsyncMock(return_value=result)
    return session


def _dijkstra_cost(graph, start, end):
    dist = {start: 0.0}
    heap = [(0.0, start)]
    while heap:
        d, u = heapq.heappop(heap)
        if u == end:
            return d
        if d > dist.get(u, math.inf):
            continue
        for v, _eid, w in graph.adjacency.get(u, []):
            pen = SIGNAL_PENALTY_HR if (graph.nodes[v].has_signal and v != end) else 0.0
            nd = d + w + pen
            if nd < dist.get(v, math.inf):
                dist[v] = nd
                heapq.heappush(heap, (nd, v))
    return math.inf


# ---------- #06 shared cost formula ----------


def _signal_trap_graph():
    """Path A: 1-2-3-4-5, 4 x 1 min edges, three signalised interior nodes.
    Path B: 1-6-5, 2 x 2.25 min edges, no signals.
    Edge-only cost favours A (4.0 < 4.5); the searched cost favours B
    (A = 4 + 3 x 20 s = 5.0 min).
    """
    nodes = [
        GraphNode(1, 25.000, 121.500),
        GraphNode(2, 25.000, 121.502, has_signal=True),
        GraphNode(3, 25.000, 121.504, has_signal=True),
        GraphNode(4, 25.000, 121.506, has_signal=True),
        GraphNode(5, 25.000, 121.508),
        GraphNode(6, 25.002, 121.504),
    ]
    mk = lambda eid, a, b: GraphEdge(eid, a, b, "Rd", 0.2, max_speed_kmh=50)  # noqa: E731
    edges = [mk(12, 1, 2), mk(23, 2, 3), mk(34, 3, 4), mk(45, 4, 5),
             mk(16, 1, 6), mk(65, 6, 5)]
    weights = {12: 1 / 60, 23: 1 / 60, 34: 1 / 60, 45: 1 / 60,
               16: 2.25 / 60, 65: 2.25 / 60}
    return _directed_graph(nodes, edges, weights)


def test_route_cost_counts_interior_signals_only():
    g = _signal_trap_graph()
    cost = route_cost_hours(g, [1, 2, 3, 4, 5], [12, 23, 34, 45])
    assert math.isclose(cost, 4 / 60 + 3 * SIGNAL_PENALTY_HR, rel_tol=1e-9)


def test_top_k_ranks_and_prices_with_signal_waits():
    g = _signal_trap_graph()
    routes = find_top_k_routes(g, 1, 5, k=3)
    assert routes[0][0] == [1, 6, 5]
    assert math.isclose(routes[0][2], 4.5 / 60, rel_tol=1e-9)
    signal_route = next(r for r in routes if r[0] == [1, 2, 3, 4, 5])
    assert math.isclose(signal_route[2], 4 / 60 + 3 * SIGNAL_PENALTY_HR, rel_tol=1e-9)
    costs = [r[2] for r in routes]
    assert costs == sorted(costs)


@pytest.mark.asyncio
async def test_plan_route_eta_includes_signal_waits():
    g = _signal_trap_graph()
    with patch.object(routing, "query_parking_near_destination",
                      new=AsyncMock(return_value=[])):
        out = await plan_optimal_route(
            session=_fake_session(), graph=g, weight_provider=None,
            origin_lat=25.000, origin_lng=121.500,
            dest_lat=25.000, dest_lng=121.508, k=3,
        )
    assert out["error"] is None
    etas = [r["estimated_time_min"] for r in out["routes"]]
    assert etas[0] == pytest.approx(4.5, abs=0.01)
    assert 5.0 in [pytest.approx(e, abs=0.01) for e in etas]
    assert etas == sorted(etas)


# ---------- #04 coverage + coordinate validation ----------


@pytest.mark.asyncio
async def test_destination_outside_network_is_rejected():
    g = _signal_trap_graph()
    out = await plan_optimal_route(
        session=_fake_session(), graph=g, weight_provider=None,
        origin_lat=25.000, origin_lng=121.500,
        dest_lat=22.6273, dest_lng=120.3014,  # Kaohsiung
    )
    assert out["routes"] == []
    assert "destination" in out["error"]
    assert "outside" in out["error"]


@pytest.mark.asyncio
async def test_origin_outside_network_is_rejected():
    g = _signal_trap_graph()
    out = await plan_optimal_route(
        session=_fake_session(), graph=g, weight_provider=None,
        origin_lat=24.80, origin_lng=121.00,
        dest_lat=25.000, dest_lng=121.508,
    )
    assert out["routes"] == []
    assert "origin" in out["error"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "coords",
    [
        (float("nan"), 121.5, 25.0, 121.508),
        (25.0, float("inf"), 25.0, 121.508),
        (91.0, 121.5, 25.0, 121.508),
        (25.0, 121.5, 25.0, 181.0),
    ],
)
async def test_invalid_coordinates_are_rejected(coords):
    g = _signal_trap_graph()
    out = await plan_optimal_route(
        _fake_session(), g, None, *coords,
    )
    assert out["routes"] == []
    assert "invalid coordinates" in out["error"]


# ---------- #13 retry widens the search ----------


@pytest.mark.asyncio
async def test_short_trip_with_long_detour_is_found():
    """Origin/destination ~1.95 km apart, the only connection loops ~6 km east,
    outside both padded boxes (min padding 2 km)."""
    nodes = [
        GraphNode(1, 25.0000, 121.5000),
        GraphNode(2, 25.0175, 121.5000),
        GraphNode(3, 25.0000, 121.5600),
        GraphNode(4, 25.0175, 121.5600),
    ]
    edges = (
        _bidi(13, 31, 1, 3, 6.05)
        + _bidi(34, 43, 3, 4, 1.95)
        + _bidi(42, 24, 4, 2, 6.05)
    )
    weights = {e.id: e.length_km / 40 for e in edges}
    g = _directed_graph(nodes, edges, weights)
    with patch.object(routing, "query_parking_near_destination",
                      new=AsyncMock(return_value=[])):
        out = await plan_optimal_route(
            session=_fake_session(), graph=g, weight_provider=None,
            origin_lat=25.0000, origin_lng=121.5000,
            dest_lat=25.0175, dest_lng=121.5000,
        )
    assert out["error"] is None
    assert out["routes"][0]["path"] == [1, 3, 4, 2]


# ---------- #14 admissible heuristic ----------


def test_astar_optimal_when_live_speed_exceeds_static_max():
    nodes = [
        GraphNode(1, 25.0, 121.50),
        GraphNode(2, 25.0, 121.51),
        GraphNode(3, 25.0, 121.52),
    ]
    edges = [
        GraphEdge(11, 1, 2, "Rd", 1.008, max_speed_kmh=50),
        GraphEdge(12, 2, 3, "Rd", 1.008, max_speed_kmh=50),
        GraphEdge(13, 1, 3, "Rd", 2.016, max_speed_kmh=50),
    ]
    weights = {11: 1.008 / 60, 12: 1.008 / 60, 13: 2.016 / 55}
    g = _directed_graph(nodes, edges, weights, static_max_kmh=50)
    result = astar(g, 1, 3)
    assert result is not None
    path, _edges, cost = result
    assert path == [1, 2, 3]
    assert math.isclose(cost, _dijkstra_cost(g, 1, 3), rel_tol=1e-9)


def test_speed_bound_tracks_weight_decreases_after_recompute():
    nodes = [GraphNode(1, 25.0, 121.50), GraphNode(2, 25.0, 121.51)]
    # length 1.2 km > 1.008 km chord, so the bound is length / weight
    edges = [GraphEdge(11, 1, 2, "Rd", 1.2, max_speed_kmh=50)]
    g = _directed_graph(nodes, edges, {11: 1.2 / 120}, static_max_kmh=50)
    assert g.heuristic_speed_kmh() == pytest.approx(120, rel=1e-6)
    g.update_weight(11, 1.2 / 30)
    g.recompute_speed_bound()
    assert g.heuristic_speed_kmh() == pytest.approx(50, rel=1e-6)


# ---------- #03 non-car road classes ----------


@pytest.mark.asyncio
async def test_from_db_skips_edges_private_cars_cannot_use():
    class _TN:
        def __init__(self, id, lat, lng):
            self.id, self.latitude, self.longitude, self.has_signal = id, lat, lng, False

    class _TE:
        def __init__(self, id, src, tgt, road_class):
            self.id = id
            self.source_node_id = src
            self.target_node_id = tgt
            self.length_km = 0.1
            self.road_class = road_class
            self.max_speed_kmh = 50
            self.oneway = True
            self.road_name = "Rd"
            self.osm_way_id = self.geojson = None

    nodes = [_TN(1, 25.0, 121.50), _TN(2, 25.0, 121.501), _TN(3, 25.0, 121.502)]
    edges = [
        _TE(101, 1, 2, "primary"),
        _TE(102, 2, 3, "busway"),
        _TE(103, 2, 3, "elevator"),
        _TE(104, 1, 3, "residential"),
        _TE(105, 3, 1, None),
    ]
    calls = {"n": 0}

    async def fake_execute(_query):
        calls["n"] += 1
        result = MagicMock()
        result.scalars.return_value.all.return_value = nodes if calls["n"] == 1 else edges
        result.all.return_value = edges
        from tests.car_fixture import fixture_policy
        result.scalar_one_or_none.return_value = fixture_policy()
        return result

    session = MagicMock()
    session.execute = fake_execute
    g = await RoadGraph.from_db(session)
    assert set(g.edges) == {101, 104, 105}
    assert all(eid not in (102, 103) for _nb, eid, _w in g.adjacency[2])


# ---------- #05 geometry ----------


def test_polyline_follows_geometry_and_orients_reverse_edges():
    nodes = [
        GraphNode(1, 25.000, 121.500),
        GraphNode(2, 25.000, 121.510),
        GraphNode(3, 25.010, 121.510),
    ]
    edges = [
        GraphEdge(12, 1, 2, "Rd", 1.2, max_speed_kmh=50),
        GraphEdge(23, 2, 3, "Rd", 1.5, max_speed_kmh=50),
    ]
    g = _directed_graph(nodes, edges, {12: 0.01, 23: 0.01})
    geoms = {
        # stored in travel direction, with a bend
        12: [(25.000, 121.500), (24.998, 121.505), (25.000, 121.510)],
        # stored REVERSED relative to travel direction 2 -> 3
        23: [(25.010, 121.510), (25.006, 121.512), (25.000, 121.510)],
    }
    poly = build_route_polyline(g, [1, 2, 3], [12, 23], geoms)
    assert poly == [
        [25.000, 121.500], [24.998, 121.505], [25.000, 121.510],
        [25.006, 121.512], [25.010, 121.510],
    ]


def test_polyline_falls_back_to_node_coordinates_without_geometry():
    nodes = [GraphNode(1, 25.0, 121.50), GraphNode(2, 25.0, 121.51)]
    edges = [GraphEdge(12, 1, 2, "Rd", 1.0, max_speed_kmh=50)]
    g = _directed_graph(nodes, edges, {12: 0.01})
    assert build_route_polyline(g, [1, 2], [12], {}) == [[25.0, 121.50], [25.0, 121.51]]


@pytest.mark.asyncio
async def test_plan_route_returns_polyline_alongside_node_coordinates():
    g = _signal_trap_graph()
    bent = {
        16: [(25.000, 121.500), (25.003, 121.501), (25.002, 121.504)],
        65: [(25.002, 121.504), (25.000, 121.508)],
    }
    with patch.object(routing, "query_parking_near_destination",
                      new=AsyncMock(return_value=[])), \
         patch.object(routing, "load_edge_geometries",
                      new=AsyncMock(return_value=bent)):
        out = await plan_optimal_route(
            session=_fake_session(), graph=g, weight_provider=None,
            origin_lat=25.000, origin_lng=121.500,
            dest_lat=25.000, dest_lng=121.508, k=1,
        )
    r0 = out["routes"][0]
    assert r0["coordinates"] == [[25.0, 121.5], [25.002, 121.504], [25.0, 121.508]]
    assert r0["polyline"] == [
        [25.000, 121.500], [25.003, 121.501], [25.002, 121.504], [25.000, 121.508],
    ]


def test_graph_build_sql_uses_same_car_classes_and_access_filter():
    """build_graph_from_osm.sql must keep the allowlist in sync with
    CAR_ROAD_CLASSES and filter by car access tags (review #03)."""
    import re
    from pathlib import Path

    sql = (Path(__file__).resolve().parents[3] / "scripts" / "build_graph_from_osm.sql").read_text(
        encoding="utf-8"
    )
    block = re.search(r"WHERE highway IN \((.*?)\)", sql, re.S).group(1)
    sql_classes = set(re.findall(r"'([a-z_]+)'", block))
    assert sql_classes == set(routing.CAR_ROAD_CLASSES)
    for tag in ("motorcar", "motor_vehicle", "vehicle", "access"):
        assert f"tags -> '{tag}'" in sql
    assert "'private'" in sql and "'no'" in sql
