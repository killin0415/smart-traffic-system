"""
A* path planning engine.

Loads the road network from PostGIS-backed `traffic_node` / `traffic_edge`
tables once at startup, then exposes:
  - RoadGraph: in-memory forward + reverse adjacency with per-edge dynamic
    weight (set by a WeightProvider; weights are absolute travel-time hours).
    Reverse adjacency mirrors forward and is rebuilt with it; reverse-BFS uses
    it without re-scanning all edges per request.
  - SearchBox + compute_search_bbox: per-request frontier pruning.
  - astar(graph, start, end, search_box, weight_overrides): with bbox check
    and per-node `has_signal` stop-wait penalty.
  - find_top_k_routes: penalty-based top-K (3.0×). Ranking and ETA use
    `route_cost_hours`, the same cost A* searches with (edge weights +
    interior signal waits), minus the alternative-route multiplier.
  - plan_optimal_route: validate coords -> project onto the nearest open
    directed road shapes -> bbox -> top-K (widening retries,
    last one unbounded) -> enrich with speed cameras, parking suggestions
    and the stored edge geometry (`polyline`).
  - query_parking_near_destination: PostGIS LATERAL join for nearby parking.
"""

from __future__ import annotations

import heapq
import json
import logging
import math
import os
from collections import Counter
from copy import copy
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.agents.parking import MAX_AVAILABILITY_AGE_MINUTES
from src.db.models import SpeedCamera, TrafficEdge, TrafficNode
from src.road_rules.policy import CarPolicy, TurnIndex
from src.road_rules.profile import CAR_ROAD_CLASSES

if TYPE_CHECKING:
    from src.agents.queue_overlay import QueueSnapshot
    from src.agents.road_snap import RoadIndex

logger = logging.getLogger(__name__)

EARTH_RADIUS_KM = 6371.0
DEFAULT_TOP_K = 3
DEFAULT_PENALTY = 3.0
_UNRESTRICTED = TurnIndex()  # in-memory fixtures only; DB graphs require a policy

# Signal-stop penalty (hours) per traffic_node with has_signal=TRUE that A*
# routes through. Default 20 s ≈ 60-90 s cycle × ~50% green ratio.
SIGNAL_PENALTY_SECONDS = float(os.getenv("SIGNAL_PENALTY_SECONDS", "20"))
SIGNAL_PENALTY_HR = SIGNAL_PENALTY_SECONDS / 3600.0

# Search-bbox tuning. Attempts run in order; the last one is unbounded so
# "no path" really means the graph has no connection (not that the box was
# too small — short trips across a river can need a long detour).
DEFAULT_PADDING_RATIO = 0.3
DEFAULT_MIN_PADDING_KM = 2.0
RETRY_PADDING_RATIO = 0.6
RETRY_MIN_PADDING_KM = 6.0

# Furthest a request coordinate may be from the road node it snaps to.
# Beyond this the point is outside the loaded network (e.g. another city)
# and we refuse instead of silently routing to an unrelated node.
MAX_SNAP_DISTANCE_KM = float(os.getenv("MAX_SNAP_DISTANCE_KM", "2.0"))

# Snap-with-reachability tuning. The floor (100) keeps the post-contraction
# Taipei graph (~30-50k nodes) at a meaningful min-reach threshold; the
# `nodes // 1000` term scales up for larger maps. Tests monkeypatch the
# module-level constant to lower it for tiny synthetic graphs.
REACHABILITY_MIN_NODES_FLOOR = 100
REACHABILITY_MAX_HOPS = 1000
REACHABILITY_MAX_VISITED = 5000
SNAP_FALLBACK_CANDIDATES = 5
SNAP_TOP_K = 15


# ---------- Data structures ----------


@dataclass
class GraphNode:
    id: int
    latitude: float
    longitude: float
    has_signal: bool = False


@dataclass
class GraphEdge:
    id: int
    source_node_id: int
    target_node_id: int
    road_name: str
    length_km: float
    road_class: str | None = None
    max_speed_kmh: int | None = None
    oneway: bool = False
    # Cached endpoint coordinates so WeightProvider can compute midpoint
    # without another graph lookup.
    source_lat_lng: tuple[float, float] | None = None
    target_lat_lng: tuple[float, float] | None = None
    osm_way_id: int | None = None


@dataclass
class RouteResult:
    path: list[int]
    edges: list[int]
    road_names: list[str]
    estimated_time_min: float
    distance_km: float
    speed_cameras: list[dict] = field(default_factory=list)
    parking_suggestions: list[dict] = field(default_factory=list)


# ---------- Haversine ----------


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in km between two (lat, lng) points."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dl = math.radians(lng2 - lng1)
    h = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(h))


# ---------- SearchBox ----------


@dataclass(frozen=True)
class SearchBox:
    lat_min: float
    lat_max: float
    lng_min: float
    lng_max: float

    def contains(self, lat: float, lng: float) -> bool:
        return (
            self.lat_min <= lat <= self.lat_max
            and self.lng_min <= lng <= self.lng_max
        )


def compute_search_bbox(
    origin_lat: float,
    origin_lng: float,
    dest_lat: float,
    dest_lng: float,
    padding_ratio: float = DEFAULT_PADDING_RATIO,
    min_padding_km: float = DEFAULT_MIN_PADDING_KM,
) -> SearchBox:
    """Compute a padded bbox around origin+dest for A* frontier pruning.

    padding_km = max(direct_distance_km × padding_ratio, min_padding_km).
    Lat/lng extents are derived from km via:
      1° lat ≈ 111.32 km
      1° lng ≈ 111.32 × cos(lat) km
    """
    direct_km = haversine_km(origin_lat, origin_lng, dest_lat, dest_lng)
    pad_km = max(direct_km * padding_ratio, min_padding_km)

    lat_pad = pad_km / 111.32
    avg_lat = (origin_lat + dest_lat) / 2.0
    lng_pad = pad_km / (111.32 * max(math.cos(math.radians(avg_lat)), 1e-6))

    lat_min = min(origin_lat, dest_lat) - lat_pad
    lat_max = max(origin_lat, dest_lat) + lat_pad
    lng_min = min(origin_lng, dest_lng) - lng_pad
    lng_max = max(origin_lng, dest_lng) + lng_pad
    return SearchBox(lat_min, lat_max, lng_min, lng_max)


# ---------- RoadGraph ----------


class RoadGraph:
    """In-memory road network graph with dynamic edge weights.

    adjacency[node_id] = [(neighbor_id, edge_id, dynamic_weight_hours), ...]
    reverse_adjacency[node_id] = [(predecessor_id, edge_id, weight_hours), ...]

    Reverse adjacency is built once at load time so per-request incoming
    reachability checks don't have to re-scan every edge. Each non-oneway
    street now lives as TWO separate `traffic_edge` rows (one per direction)
    courtesy of the SQL rebuild, so each edge_id appears exactly once in
    forward adjacency (at its source) and once in reverse (at its target).

    Initial weights are 0 until WeightProvider.apply_to_graph() runs in
    the lifespan; A* before that point is undefined behaviour.
    """

    def __init__(self) -> None:
        self.policy: CarPolicy | None = None
        self.turns: TurnIndex | None = None
        self.actual_ids: dict[int, int] = {}
        self.roads: RoadIndex | None = None
        self.intervals: dict[int, tuple[float, float]] = {}
        self.clips: dict[int, list[tuple[float, float]]] = {}
        self.nodes: dict[int, GraphNode] = {}
        self.edges: dict[int, GraphEdge] = {}
        self.adjacency: dict[int, list[tuple[int, int, float]]] = {}
        self.reverse_adjacency: dict[int, list[tuple[int, int, float]]] = {}
        self.max_speed_kmh: int = 1
        # Upper bound on straight-line km per hour of weight over all edges,
        # i.e. the fastest any edge can be traversed "as the crow flies".
        # Kept >= the true value so the A* heuristic stays admissible even
        # when live (VD) speeds exceed the static max speed.
        self._dynamic_speed_bound_kmh: float = 0.0

    def frozen(self) -> RoadGraph:
        """Pin one policy minute for snaps, retries, alternatives and comparison."""
        if self.turns is not None or self.policy is None:
            return self
        view = copy(self)
        view.turns = self.policy.at()
        return view

    def physical(self, eid: int) -> int:
        return self.actual_ids.get(eid, eid)

    def anchors(self, nodes: list[int], edges: list[int]) -> list[int]:
        """Wire IDs are always real DB anchors. Only polyline is clipped."""
        if not edges:
            return [n for n in nodes if n >= 0]
        return [
            self.edges[self.physical(edges[0])].source_node_id,
            *nodes[1:-1],
            self.edges[self.physical(edges[-1])].target_node_id,
        ]

    def index_roads(self, shapes: dict[int, list[tuple[float, float]]]) -> None:
        from src.agents.road_snap import RoadIndex

        self.roads = RoadIndex(self, shapes)

    @classmethod
    async def from_db(cls, session: AsyncSession) -> RoadGraph:
        """Load all nodes + edges from DB and build graph."""
        graph = cls()

        node_rows = (await session.execute(select(TrafficNode))).scalars().all()
        for n in node_rows:
            graph.nodes[n.id] = GraphNode(
                id=n.id,
                latitude=n.latitude,
                longitude=n.longitude,
                has_signal=bool(n.has_signal),
            )

        del node_rows
        # Fetch geometries once, without hydrating 150k ORM objects or
        # exceeding the bind limit with an IN clause containing the whole map.
        edge_rows = (await session.execute(text("""
            SELECT id, source_node_id, target_node_id, road_name, length_km, road_class,
                   max_speed_kmh, oneway, osm_way_id, ST_AsGeoJSON(geom) AS geojson
            FROM traffic_edge ORDER BY id
        """))).all()
        shapes = {}
        skipped_by_class: dict[str, int] = {}
        for e in edge_rows:
            if e.road_class is not None and e.road_class not in CAR_ROAD_CLASSES:
                skipped_by_class[e.road_class] = skipped_by_class.get(e.road_class, 0) + 1
                continue
            src = graph.nodes.get(e.source_node_id)
            tgt = graph.nodes.get(e.target_node_id)
            ge = GraphEdge(
                id=e.id,
                source_node_id=e.source_node_id,
                target_node_id=e.target_node_id,
                road_name=e.road_name or "",
                length_km=e.length_km,
                road_class=e.road_class,
                max_speed_kmh=e.max_speed_kmh,
                oneway=bool(e.oneway),
                source_lat_lng=(src.latitude, src.longitude) if src else None,
                target_lat_lng=(tgt.latitude, tgt.longitude) if tgt else None,
                osm_way_id=e.osm_way_id,
            )
            graph.edges[e.id] = ge
            if e.geojson:
                shapes[e.id] = [(y, x) for x, y in json.loads(e.geojson)["coordinates"]]
            # Forward adjacency only: the SQL rebuild emits a separate
            # traffic_edge row per direction for non-oneway streets, so we
            # MUST NOT mirror the entry here (doing so would double-count).
            graph.adjacency.setdefault(e.source_node_id, []).append(
                (e.target_node_id, e.id, 0.0)
            )
            if e.max_speed_kmh and e.max_speed_kmh > graph.max_speed_kmh:
                graph.max_speed_kmh = e.max_speed_kmh

        del edge_rows
        # Ensure every node has both adjacency entries (even if isolated).
        for nid in graph.nodes:
            graph.adjacency.setdefault(nid, [])
            graph.reverse_adjacency.setdefault(nid, [])

        # Build reverse adjacency from the just-built forward dict (O(E)).
        for u, neighbors in graph.adjacency.items():
            for v, eid, w in neighbors:
                graph.reverse_adjacency.setdefault(v, []).append((u, eid, w))

        if not graph.nodes or not graph.edges:
            raise ValueError("empty car graph; run data-init")
        # Read in the same transaction as the graph. A missing, modified
        # or legacy snapshot is never equivalent to zero restrictions.
        doc = (await session.execute(text("SELECT rules FROM verified_car_policy"))).scalar_one_or_none()
        graph.policy = CarPolicy.published(doc, {
            e.id: (e.source_node_id, e.target_node_id) for e in graph.edges.values()
        })
        graph.index_roads(shapes)

        logger.info(
            "RoadGraph loaded: %d nodes (%d signal), %d edges, max_speed=%d km/h",
            len(graph.nodes),
            sum(1 for n in graph.nodes.values() if n.has_signal),
            len(graph.edges),
            graph.max_speed_kmh,
        )
        if skipped_by_class:
            logger.info(
                "RoadGraph skipped %d edges not open to private cars: %s",
                sum(skipped_by_class.values()), skipped_by_class,
            )
        return graph

    @staticmethod
    def _crow_km(edge: GraphEdge) -> float:
        """max(stored length, endpoint chord) — the straight-line distance an
        edge can cover, never less than what the heuristic measures."""
        chord = 0.0
        if edge.source_lat_lng is not None and edge.target_lat_lng is not None:
            chord = haversine_km(*edge.source_lat_lng, *edge.target_lat_lng)
        return max(float(edge.length_km or 0.0), chord)

    def _note_speed(self, edge: GraphEdge, weight_hours: float) -> None:
        if weight_hours <= 0:
            return
        speed = self._crow_km(edge) / weight_hours
        self._dynamic_speed_bound_kmh = max(self._dynamic_speed_bound_kmh, speed)

    def recompute_speed_bound(self) -> None:
        """Recompute the heuristic speed bound from current weights. Call after
        a bulk reweight (weights may have risen, which tightens the bound)."""
        self._dynamic_speed_bound_kmh = 0.0
        for neighbors in self.adjacency.values():
            for _nb, eid, w in neighbors:
                edge = self.edges.get(eid)
                if edge is not None:
                    self._note_speed(edge, w)

    def heuristic_speed_kmh(self) -> float:
        """Speed used by the A* heuristic: never below any edge's effective
        straight-line speed, so haversine / speed never overestimates."""
        return max(self._dynamic_speed_bound_kmh, float(self.max_speed_kmh), 1.0)

    def update_weight(self, edge_id: int, new_weight: float) -> None:
        """Set the dynamic weight (in hours) of a single edge.

        Updates the single forward entry in `adjacency[source]` and the
        single reverse entry in `reverse_adjacency[target]`. With the SQL
        rebuild, each direction of a bidirectional street has its own
        edge_id, so each id appears exactly once in each dict.
        """
        edge = self.edges.get(edge_id)
        if edge is None:
            return
        w = max(float(new_weight), 1e-6)
        self._note_speed(edge, w)

        forward = self.adjacency.get(edge.source_node_id, [])
        for i, (nb, eid, _w) in enumerate(forward):
            if eid == edge_id and nb == edge.target_node_id:
                forward[i] = (nb, eid, w)
                break

        reverse = self.reverse_adjacency.get(edge.target_node_id, [])
        for i, (nb, eid, _w) in enumerate(reverse):
            if eid == edge_id and nb == edge.source_node_id:
                reverse[i] = (nb, eid, w)
                break

    def get_weight(self, edge_id: int) -> float:
        """Read current dynamic weight (hours) of an edge."""
        edge = self.edges.get(edge_id)
        if edge is None:
            return math.inf
        for nb, eid, w in self.adjacency.get(edge.source_node_id, []):
            if eid == edge_id and nb == edge.target_node_id:
                return w
        return math.inf

    def degree(self, node_id: int) -> int:
        """Undirected degree — distinct neighbours via outgoing OR incoming
        edges. Used by `snap_to_graph` to prefer real intersections; counting
        only outgoing would skip oneway-sink nodes that ARE legitimate
        intersections.
        """
        nbrs: set[int] = set()
        for nb, _eid, _w in self.adjacency.get(node_id, []):
            nbrs.add(nb)
        for nb, _eid, _w in self.reverse_adjacency.get(node_id, []):
            nbrs.add(nb)
        return len(nbrs)


# ---------- Snap to graph ----------


def snap_to_graph(
    lat: float,
    lng: float,
    graph: RoadGraph,
    k: int = SNAP_TOP_K,
    return_top_n: int = 1,
) -> int | list[int] | None:
    """Find the nearest K nodes, ranked by degree-desc then distance-asc.

    Return type is determined by `return_top_n`:
      - return_top_n == 1 (default) -> `int | None` (the best single node)
      - return_top_n >= 2           -> `list[int]` (up to N best nodes,
        truncated when graph has fewer nodes than requested; empty list
        when graph is empty)
    """
    if not graph.nodes:
        return [] if return_top_n >= 2 else None

    distances = [
        (haversine_km(lat, lng, n.latitude, n.longitude), n.id)
        for n in graph.nodes.values()
    ]
    distances.sort(key=lambda x: x[0])
    top_k = distances[: max(k, 1)]

    ranked = sorted(top_k, key=lambda x: (-graph.degree(x[1]), x[0]))

    if return_top_n >= 2:
        return [nid for _, nid in ranked[:return_top_n]]
    return ranked[0][1]


# ---------- Reachability helpers ----------


def _has_outgoing_reach(graph: RoadGraph, node_id: int, min_reach: int) -> bool:
    """Limited forward BFS — is there a path out of `node_id` to >= `min_reach`
    other nodes? Capped at REACHABILITY_MAX_HOPS hops and REACHABILITY_MAX_VISITED
    nodes; returns True as soon as the threshold is crossed.
    """
    if node_id not in graph.adjacency:
        return False
    visited: set[int] = {node_id}
    frontier: list[int] = [node_id]
    hops = 0
    while frontier:
        if hops >= REACHABILITY_MAX_HOPS or len(visited) >= REACHABILITY_MAX_VISITED:
            break
        next_frontier: list[int] = []
        for u in frontier:
            for nb, _eid, _w in graph.adjacency.get(u, []):
                if nb in visited:
                    continue
                visited.add(nb)
                if len(visited) - 1 >= min_reach:
                    return True
                next_frontier.append(nb)
        frontier = next_frontier
        hops += 1
    return len(visited) - 1 >= min_reach


def _has_incoming_reach(graph: RoadGraph, node_id: int, min_reach: int) -> bool:
    """Mirror of `_has_outgoing_reach` over `reverse_adjacency` — is there a
    path INTO `node_id` from >= `min_reach` other nodes?"""
    if node_id not in graph.reverse_adjacency:
        return False
    visited: set[int] = {node_id}
    frontier: list[int] = [node_id]
    hops = 0
    while frontier:
        if hops >= REACHABILITY_MAX_HOPS or len(visited) >= REACHABILITY_MAX_VISITED:
            break
        next_frontier: list[int] = []
        for u in frontier:
            for nb, _eid, _w in graph.reverse_adjacency.get(u, []):
                if nb in visited:
                    continue
                visited.add(nb)
                if len(visited) - 1 >= min_reach:
                    return True
                next_frontier.append(nb)
        frontier = next_frontier
        hops += 1
    return len(visited) - 1 >= min_reach


def _pick_reachable_candidate(
    graph: RoadGraph,
    candidates: list[int],
    min_reach: int,
    direction: str,
    coord: tuple[float, float],
) -> int:
    """Walk candidates in order, return the first one whose reach >= min_reach.

    Falls back to candidates[0] if none pass, logging a warning (degraded
    behaviour — A* still gets to try, BFS is a cheap heuristic that can
    misjudge edge cases).
    """
    probe = _has_outgoing_reach if direction == "outgoing" else _has_incoming_reach
    for c in candidates:
        if probe(graph, c, min_reach):
            return c
    degrees = [(c, graph.degree(c)) for c in candidates]
    logger.warning(
        "snap-with-reachability: all %d candidates failed %s-reach for "
        "(%.5f, %.5f); falling back to first. candidates=%s",
        len(candidates), direction, coord[0], coord[1], degrees,
    )
    return candidates[0]


# ---------- A* ----------


def astar(
    graph: RoadGraph,
    start_id: int,
    end_id: int,
    weight_overrides: dict[int, float] | None = None,
    search_box: SearchBox | None = None,
) -> tuple[list[int], list[int], float] | None:
    """A* shortest path with optional bbox pruning + signal-stop penalty.

    Heuristic: haversine_km(current, end) / graph.heuristic_speed_kmh().
    That speed bounds every edge's straight-line speed under the *current*
    weights (not just the static speed limit), so the heuristic stays
    admissible when live speeds exceed it; the signal penalty only adds cost.

    Returns (node_path, edge_path, total_cost_hours) or None if unreachable.
    `weight_overrides[edge_id]` lets callers apply temporary penalties without
    mutating graph (used by find_top_k_routes).
    """
    if start_id == end_id:
        return ([start_id], [], 0.0)
    if start_id not in graph.nodes or end_id not in graph.nodes:
        return None

    turns = graph.frozen().turns or _UNRESTRICTED
    end_node = graph.nodes[end_id]
    speed_bound = graph.heuristic_speed_kmh()
    # Removing a queue can make an edge faster than the live upper bound.
    for eid, weight in (weight_overrides or {}).items():
        if eid in graph.edges:
            speed = graph._crow_km(graph.edges[eid]) / weight if weight > 0 else math.inf
            speed_bound = max(speed_bound, speed)

    def h(node_id: int) -> float:
        n = graph.nodes[node_id]
        return haversine_km(n.latitude, n.longitude, end_node.latitude, end_node.longitude) / speed_bound

    # Arrivals at the same junction can have different legal successors. Only
    # the relevant suffix of the approach (including via ways) is needed.
    start = (start_id, 0)
    counter = 0
    open_heap = [(h(start_id), counter, 0.0, start)]
    came_from: dict[tuple[int, int], tuple[tuple[int, int], int]] = {}
    g_score = {start: 0.0}

    while open_heap:
        _, _, current_g, state = heapq.heappop(open_heap)
        if current_g != g_score[state]:
            continue
        current, prefix = state
        if current == end_id:
            return _reconstruct(came_from, start, state, current_g)

        for nb, eid, base_w in graph.adjacency.get(current, []):
            neighbor = graph.nodes.get(nb)
            if neighbor is None:
                continue
            # 9.3 — bbox check first to prune frontier.
            if search_box is not None and not search_box.contains(neighbor.latitude, neighbor.longitude):
                continue
            suffix = turns.advance(prefix, graph.physical(eid))
            if suffix is None:
                continue
            successor = (nb, suffix)
            # 9.3b — signal penalty for has_signal nodes (skip end node).
            edge_weight = weight_overrides.get(eid, base_w) if weight_overrides else base_w
            penalty = SIGNAL_PENALTY_HR if (neighbor.has_signal and nb != end_id) else 0.0
            tentative = current_g + edge_weight + penalty
            if tentative < g_score.get(successor, math.inf):
                g_score[successor] = tentative
                came_from[successor] = (state, eid)
                counter += 1
                heapq.heappush(open_heap, (tentative + h(nb), counter, tentative, successor))

    return None


def _reconstruct(
    came_from: dict[tuple[int, int], tuple[tuple[int, int], int]],
    start: tuple[int, int],
    end: tuple[int, int],
    total_cost: float,
) -> tuple[list[int], list[int], float]:
    nodes: list[int] = [end[0]]
    edges: list[int] = []
    cur = end
    while cur != start:
        prev, eid = came_from[cur]
        nodes.append(prev[0])
        edges.append(eid)
        cur = prev
    nodes.reverse()
    edges.reverse()
    return nodes, edges, total_cost


# ---------- Top-K penalty-based ----------


def _interior_signal_count(graph: RoadGraph, nodes: list[int]) -> int:
    return sum(
        1 for nid in nodes[1:-1]
        if (n := graph.nodes.get(nid)) is not None and n.has_signal
    )


def route_cost_hours(graph: RoadGraph, nodes: list[int], edges: list[int]) -> float:
    """Travel time of a path under the cost model A* searches with: live edge
    weights + SIGNAL_PENALTY_HR per signalised *interior* node (start and end
    nodes never wait). Used for ranking, ETA and parking attachment."""
    edge_cost = sum(graph.get_weight(eid) for eid in edges)
    return edge_cost + _interior_signal_count(graph, nodes) * SIGNAL_PENALTY_HR


def find_top_k_routes(
    graph: RoadGraph,
    start_id: int,
    end_id: int,
    k: int = DEFAULT_TOP_K,
    penalty: float = DEFAULT_PENALTY,
    search_box: SearchBox | None = None,
) -> list[tuple[list[int], list[int], float]]:
    """Penalty-based top-K. After each A* run, multiply used edges' weight by
    `penalty` and rerun. Final cost is recomputed with `route_cost_hours`
    (live weights + signal waits — only the alternative-route multiplier is
    removed) and routes are sorted by it. Duplicate paths are filtered.
    """
    graph = graph.frozen()
    overrides: dict[int, float] = {}
    results: list[tuple[list[int], list[int], float]] = []
    seen_edge_sets: set[tuple[int, ...]] = set()

    for _ in range(max(k, 1)):
        result = astar(graph, start_id, end_id, weight_overrides=overrides, search_box=search_box)
        if result is None:
            break
        nodes, edges, _penalized_cost = result
        edge_key = tuple(graph.physical(eid) for eid in edges)
        if edge_key in seen_edge_sets:
            break
        seen_edge_sets.add(edge_key)

        # Real cost: same model as the search, without the top-K overrides.
        results.append((nodes, edges, route_cost_hours(graph, nodes, edges)))

        # The multiplier is per directed road, not per synthetic connector.
        # Otherwise A* can evade it by driving past a pin and turning back.
        used = set(edge_key)
        aliases = {eid for eid, physical in graph.actual_ids.items() if physical in used}
        for eid in used | aliases:
            base_w = graph.get_weight(eid)
            overrides[eid] = overrides.get(eid, base_w) * penalty

    results.sort(key=lambda r: r[2])
    return results


# ---------- Parking lookup ----------


_PARKING_NEAR_QUERY = text(
    """
    SELECT
        pl.id,
        pl.name,
        pl.address,
        pl.latitude,
        pl.longitude,
        pa.available_car,
        ST_Distance(pl.geom::geography, ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography) AS distance_m
    FROM parking_lot pl
    CROSS JOIN LATERAL (
        SELECT available_car
        FROM parking_availability
        WHERE lot_id = pl.id
          AND ts >= now() - make_interval(mins => :max_age_min)
        ORDER BY ts DESC
        LIMIT 1
    ) pa
    WHERE ST_DWithin(
        pl.geom::geography,
        ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography,
        :radius_m
    )
      AND pa.available_car IS NOT NULL
      AND pa.available_car >= :min_avail
    ORDER BY distance_m ASC
    LIMIT :top_n
    """
)


async def query_parking_near_destination(
    session: AsyncSession,
    lat: float,
    lng: float,
    radius_km: float = 1.0,
    top: int = 5,
    min_available: int = 10,
    max_age_minutes: int = MAX_AVAILABILITY_AGE_MINUTES,
) -> list[dict]:
    """Return the nearest parking lots to (lat, lng) with at least
    `min_available` empty car spaces, ordered by distance ascending.

    Only a lot's latest reading counts, and only if it is newer than
    `max_age_minutes`: a stale count is not a free space.
    """
    rows = (
        await session.execute(
            _PARKING_NEAR_QUERY,
            {
                "lat": lat,
                "lng": lng,
                "radius_m": radius_km * 1000,
                "min_avail": min_available,
                "max_age_min": int(max_age_minutes),
                "top_n": top,
            },
        )
    ).all()
    return [
        {
            "id": r.id,
            "name": r.name,
            "address": r.address,
            "latitude": r.latitude,
            "longitude": r.longitude,
            "available_car": int(r.available_car),
            "distance_m": round(float(r.distance_m), 1),
        }
        for r in rows
    ]


_PARKING_FRESH_QUERY = text(
    """
    SELECT EXISTS (
        SELECT 1 FROM parking_availability
        WHERE ts >= now() - make_interval(mins => :max_age_min)
          AND available_car IS NOT NULL
    )
    """
)


async def parking_data_fresh(
    session: AsyncSession,
    max_age_minutes: int = MAX_AVAILABILITY_AGE_MINUTES,
) -> bool:
    """True when any lot has a usable reading newer than `max_age_minutes`."""
    row = await session.execute(_PARKING_FRESH_QUERY, {"max_age_min": int(max_age_minutes)})
    return bool(row.scalar())


async def _parking_for_destination(
    session: AsyncSession, lat: float, lng: float,
) -> tuple[list[dict], str]:
    """Suggestions plus a status that tells "no data" apart from "no space":
    'ok', 'none_nearby' (fresh data, nothing suitable) or 'unavailable'."""
    try:
        suggestions = await query_parking_near_destination(session, lat, lng)
        if suggestions:
            return suggestions, "ok"
        if await parking_data_fresh(session):
            return [], "none_nearby"
        return [], "unavailable"
    except Exception as exc:  # noqa: BLE001 - parking is optional; never hide a valid route
        logger.warning("parking lookup failed: %s", type(exc).__name__)
        return [], "unavailable"


# ---------- Queue comparison ----------


@dataclass(frozen=True)
class _OriginalRoute:
    nodes: list[int]
    edges: list[int]
    cost_hours: float
    delay_hours: float
    rerouted: bool


def _compare_without_queue(
    graph: RoadGraph, snapshot: QueueSnapshot, start_id: int, end_id: int,
    bbox: SearchBox | None, chosen_hours: float,
) -> _OriginalRoute | None:
    overrides = {
        eid: edge.base_hours for eid, edge in snapshot.edges.items() if edge.penalty_hours > 0
    }
    if not overrides:
        return None
    original = astar(graph, start_id, end_id, weight_overrides=overrides, search_box=bbox)
    if original is None:
        return None
    nodes, edges, _ = original
    delay = snapshot.delay_hours(edges)
    if not delay:
        return None
    cost = route_cost_hours(graph, nodes, edges)
    saved_s = (cost - chosen_hours) * 3600
    # Suppress floating-point noise at exactly one second, not display rounding.
    rerouted = saved_s > 1 and not math.isclose(saved_s, 1, abs_tol=1e-9, rel_tol=0)
    return _OriginalRoute(nodes, edges, cost, delay, rerouted)


def _route_coordinates(graph: RoadGraph, nodes: list[int]) -> list[list[float]]:
    coordinates = []
    for nid in nodes:
        node = graph.nodes.get(nid)
        if node is None:
            logger.warning("path contains node %s missing from graph; skipping in coordinates", nid)
            continue
        coordinates.append([node.latitude, node.longitude])
    return coordinates


def _queue_cameras(
    graph: RoadGraph, snapshot: QueueSnapshot, edges: list[int],
    geometries: dict[int, list[tuple[float, float]]], *, delayed_only: bool = False,
) -> list[dict]:
    cameras = []
    for eid, visits in Counter(edges).items():
        delay = snapshot.edges.get(eid)
        if delay is None:
            continue
        edge = graph.edges[eid]
        shape = build_route_polyline(
            graph, [edge.source_node_id, edge.target_node_id], [eid], geometries
        )
        for cid in delay.camera_ids:
            camera = snapshot.cameras[cid]
            level = camera.traffic_level
            if delayed_only and level not in ("moderate", "heavy"):
                continue
            contribution = visits * delay.penalty_hours if cid == delay.winner_id else 0.0
            cameras.append({
                "camera_id": cid, "name": camera.name,
                "latitude": camera.latitude, "longitude": camera.longitude,
                "state": camera.state, "traffic_level": level,
                "consecutive_uncleared": camera.consecutive_uncleared,
                "cycles": list(camera.cycles), "observed_at": camera.observed_at,
                "snapshot_url": camera.snapshot_url,
                "approach_edge_id": graph.physical(eid), "approach_coordinates": shape,
                "penalty_min": round(contribution * 60, 2),
                "penalty_seconds": round(contribution * 3600, 3),
            })
    return cameras


# ---------- Entry point ----------


async def plan_optimal_route(
    session: AsyncSession,
    graph: RoadGraph,
    weight_provider,
    origin_lat: float,
    origin_lng: float,
    dest_lat: float,
    dest_lng: float,
    user_id: str | None = None,  # Phase-2 personalization hook
    k: int = DEFAULT_TOP_K,
) -> dict:
    """Plan top-K routes from origin to destination.

    Returns a JSON-serialisable RouteResponse. Graph search and comparison use
    one synchronous view of current weights; I/O only enriches those results.
    `user_id` is reserved for PersonalizedWeightProvider; Phase 1 ignores it.
    """
    from src.agents.queue_overlay import EMPTY_SNAPSHOT
    from src.agents.road_snap import passes_camera, project_trip
    from src.mcp_servers.routing_tool import (
        EndpointAdjustment,
        QueueBaseline,
        RouteItem,
        RouteResponse,
        TimeBreakdown,
    )

    _ = user_id

    if not graph.nodes:
        return RouteResponse(routes=[], error="road network not loaded").model_dump()

    if not all(
        _valid_coordinate(lat, lng)
        for lat, lng in ((origin_lat, origin_lng), (dest_lat, dest_lng))
    ):
        return RouteResponse(
            routes=[],
            error="invalid coordinates: latitude must be within [-90, 90] and "
                  "longitude within [-180, 180]",
        ).model_dump()

    graph = graph.frozen()
    take_snapshot = getattr(weight_provider, "snapshot", None)
    snapshot = take_snapshot() if callable(take_snapshot) else EMPTY_SNAPSHOT
    points = (origin_lat, origin_lng), (dest_lat, dest_lng)
    adjustments: list[EndpointAdjustment] = []
    if graph.roads is not None:
        whole = graph, snapshot
        pins = []
        for label, point in zip(("origin", "destination"), points, strict=True):
            snap = graph.roads.nearest(graph, point, MAX_SNAP_DISTANCE_KM)
            if snap is None:
                return RouteResponse(
                    routes=[], error=f"{label} is outside the open road network coverage "
                                     f"(limit {MAX_SNAP_DISTANCE_KM:.1f} km)",
                ).model_dump()
            pins.append(snap)
        graph, snapshot, start_id, end_id = project_trip(graph, snapshot, *pins)
    else:
        # Legacy, hand-built graphs have no geometry. All DB graphs are indexed.
        reach_min = max(REACHABILITY_MIN_NODES_FLOOR, len(graph.nodes) // 1000)
        skip_reach = len(graph.nodes) < reach_min

        endpoints: list[int] = []
        for label, lat, lng, direction in (
            ("origin", origin_lat, origin_lng, "outgoing"),
            ("destination", dest_lat, dest_lng, "incoming"),
        ):
            candidates = snap_to_graph(lat, lng, graph, return_top_n=SNAP_FALLBACK_CANDIDATES)
            if not candidates:
                return RouteResponse(
                    routes=[], error=f"could not snap {label} to graph",
                ).model_dump()
            near = [
                c for c in candidates
                if _node_distance_km(graph, c, lat, lng) <= MAX_SNAP_DISTANCE_KM
            ]
            if not near:
                nearest_km = min(_node_distance_km(graph, c, lat, lng) for c in candidates)
                return RouteResponse(
                    routes=[],
                    error=(
                        f"{label} is outside the road network coverage (nearest road "
                        f"{nearest_km:.1f} km away, limit {MAX_SNAP_DISTANCE_KM:.1f} km)"
                    ),
                ).model_dump()
            if skip_reach:
                endpoints.append(near[0])
            else:
                endpoints.append(_pick_reachable_candidate(
                    graph, near, reach_min, direction=direction, coord=(lat, lng),
                ))
        start_id, end_id = endpoints
    raw_routes, bbox = _search_widening(graph, start_id, end_id, *points, k)
    if not raw_routes and graph.roads is not None:
        # The nearest road may be behind a gate or inside a pedestrian zone.
        moved = graph.roads.reconnect(whole[0], points, tuple(pins), MAX_SNAP_DISTANCE_KM)
        if moved is not None:
            graph, snapshot, start_id, end_id = project_trip(*whole, *moved)
            raw_routes, bbox = _search_widening(graph, start_id, end_id, moved[0].point, moved[1].point, k)
            adjustments = [
                EndpointAdjustment(
                    endpoint=label, latitude=new.point[0], longitude=new.point[1],
                    distance_m=round(haversine_km(*point, *new.point) * 1000),
                )
                for label, point, old, new in zip(("origin", "destination"), points, pins, moved, strict=True)
                if new is not old
            ]

    if not raw_routes:
        return RouteResponse(
            routes=[],
            error="no path found between origin and destination",
        ).model_dump()

    # Do not yield until every cost and the rerouting decision have been fixed.
    original = _compare_without_queue(graph, snapshot, start_id, end_id, bbox, raw_routes[0][2])
    timings = []
    for nodes, edges, cost_hours in raw_routes:
        # The ranked cost already includes both waits. Split it before rounding
        # rather than re-reading mutable edge weights after the DB queries.
        signals = _interior_signal_count(graph, nodes)
        signal_hours = signals * SIGNAL_PENALTY_HR
        queue_hours = snapshot.delay_hours(edges)
        driving_hours = max(0.0, cost_hours - signal_hours - queue_hours)
        breakdown = TimeBreakdown(
            driving_seconds=round(driving_hours * 3600, 3),
            signal_count=signals,
            signal_seconds=round(signal_hours * 3600, 3),
            queue_seconds=round(queue_hours * 3600, 3),
        )
        timings.append((breakdown, round(queue_hours * 60, 2)))

    # Aggregate edges -> one DB query for speed cameras.
    all_edge_ids = {graph.physical(eid) for _, edges, _ in raw_routes for eid in edges}
    cameras_by_edge: dict[int, list[dict]] = {}
    if all_edge_ids:
        cam_rows = (
            await session.execute(
                select(SpeedCamera).where(SpeedCamera.nearest_edge_id.in_(all_edge_ids))
            )
        ).scalars().all()
        for c in cam_rows:
            cameras_by_edge.setdefault(c.nearest_edge_id, []).append(
                {
                    "latitude": c.latitude,
                    "longitude": c.longitude,
                    "direction": c.direction,
                    "speed_limit": c.speed_limit,
                    "address": c.address,
                }
            )

    # Parking suggestions only attach to the best route.
    parking_suggestions, parking_status = await _parking_for_destination(
        session, dest_lat, dest_lng,
    )

    if graph.roads is not None:
        geometries = graph.roads.shapes
    else:
        if original is not None:
            all_edge_ids.update(original.edges)
        try:
            geometries = await load_edge_geometries(session, all_edge_ids)
        except Exception as exc:  # noqa: BLE001 - optional drawing data for legacy fixtures
            logger.warning("load_edge_geometries failed (%s); polylines fall back to nodes", exc)
            geometries = {}

    routes_out: list[RouteItem] = []
    for idx, (nodes, edges, cost_hours) in enumerate(raw_routes):
        breakdown, queue_delay_min = timings[idx]
        edge_objs = [graph.edges[eid] for eid in edges]
        road_names = _dedupe_preserve_order([e.road_name for e in edge_objs if e.road_name])
        distance_km = sum(e.length_km for e in edge_objs)
        # A camera is stored once per enforced direction; list it once per route
        # even if the route covers both directions.
        cameras: list[dict] = []
        seen_cams: set[tuple[float, float]] = set()
        for eid in edges:
            for cam in cameras_by_edge.get(graph.physical(eid), []):
                key = (cam["latitude"], cam["longitude"])
                if key not in seen_cams and passes_camera(graph, eid, cam):
                    seen_cams.add(key)
                    cameras.append(cam)
        anchors = graph.anchors(nodes, edges)
        routes_out.append(
            RouteItem(
                path=anchors,
                edges=[graph.physical(eid) for eid in edges],
                coordinates=_route_coordinates(graph, anchors),
                polyline=build_route_polyline(graph, nodes, edges, geometries),
                road_names=road_names,
                estimated_time_min=round(cost_hours * 60.0, 2),
                time_breakdown=breakdown,
                queue_delay_min=queue_delay_min,
                queue_cameras=_queue_cameras(graph, snapshot, edges, geometries),
                distance_km=round(distance_km, 3),
                speed_cameras=cameras,
                parking_suggestions=parking_suggestions if idx == 0 else [],
                parking_status=parking_status if idx == 0 else None,
            )
        )

    baseline = None
    if original is not None:
        baseline = QueueBaseline(
            edges=[graph.physical(eid) for eid in original.edges],
            coordinates=_route_coordinates(graph, graph.anchors(original.nodes, original.edges)),
            polyline=build_route_polyline(graph, original.nodes, original.edges, geometries),
            estimated_time_min=round(original.cost_hours * 60, 2),
            estimated_time_min_without_queue=round((original.cost_hours - original.delay_hours) * 60, 2),
            rerouted=original.rerouted,
            queue_cameras=_queue_cameras(
                graph, snapshot, original.edges, geometries, delayed_only=True,
            ),
        )
    return RouteResponse(
        routes=routes_out, queue_baseline=baseline, endpoint_adjustments=adjustments,
    ).model_dump()


def _search_widening(
    graph: RoadGraph, start_id: int, end_id: int,
    origin: tuple[float, float], dest: tuple[float, float], k: int,
) -> tuple[list[tuple[list[int], list[int], float]], SearchBox | None]:
    """Routes from the first box that has any, plus that box (None: whole graph)."""
    for padding_ratio, min_padding_km in (
        (DEFAULT_PADDING_RATIO, DEFAULT_MIN_PADDING_KM),
        (RETRY_PADDING_RATIO, RETRY_MIN_PADDING_KM),
    ):
        bbox = compute_search_bbox(
            *origin, *dest, padding_ratio=padding_ratio, min_padding_km=min_padding_km,
        )
        routes = find_top_k_routes(graph, start_id, end_id, k=k, search_box=bbox)
        if routes:
            return routes, bbox
    return find_top_k_routes(graph, start_id, end_id, k=k, search_box=None), None


def _valid_coordinate(lat: float, lng: float) -> bool:
    try:
        lat_f, lng_f = float(lat), float(lng)
    except (TypeError, ValueError):
        return False
    return (
        math.isfinite(lat_f) and math.isfinite(lng_f)
        and -90.0 <= lat_f <= 90.0 and -180.0 <= lng_f <= 180.0
    )


def _node_distance_km(graph: RoadGraph, node_id: int, lat: float, lng: float) -> float:
    n = graph.nodes[node_id]
    return haversine_km(lat, lng, n.latitude, n.longitude)


# ---------- Route geometry ----------


async def load_edge_geometries(
    session: AsyncSession, edge_ids: set[int] | list[int],
) -> dict[int, list[tuple[float, float]]]:
    """Fetch the stored LineString of each edge as [(lat, lng), ...] in the
    order it is stored (orientation is fixed later, per travel direction)."""
    ids = sorted({int(e) for e in edge_ids})
    if not ids:
        return {}
    rows = (
        await session.execute(
            select(TrafficEdge.id, func.ST_AsGeoJSON(TrafficEdge.geom))
            .where(TrafficEdge.id.in_(ids))
            .where(TrafficEdge.geom.is_not(None))
        )
    ).all()
    out: dict[int, list[tuple[float, float]]] = {}
    for row in rows:
        eid, geojson = row[0], row[1]
        if not isinstance(geojson, str):
            continue
        coords = json.loads(geojson).get("coordinates") or []
        pts = [(float(c[1]), float(c[0])) for c in coords if len(c) >= 2]
        if len(pts) >= 2:
            out[int(eid)] = pts
    return out


def build_route_polyline(
    graph: RoadGraph,
    nodes: list[int],
    edges: list[int],
    geometries: dict[int, list[tuple[float, float]]],
) -> list[list[float]]:
    """Concatenate the shapes of `edges` in travel order into one [lat, lng]
    polyline. Each stored shape is flipped when its last point is nearer the
    edge's source node than its first point; edges without a stored shape
    contribute a straight segment between their two nodes. Consecutive
    duplicate points are dropped."""
    out: list[list[float]] = []

    def push(lat: float, lng: float) -> None:
        if not out or out[-1][0] != lat or out[-1][1] != lng:
            out.append([lat, lng])

    if not edges:
        for nid in nodes:
            if (n := graph.nodes.get(nid)) is not None:
                push(n.latitude, n.longitude)
        return out

    for eid in edges:
        edge = graph.edges.get(eid)
        if edge is None:
            continue
        src = graph.nodes.get(edge.source_node_id)
        tgt = graph.nodes.get(edge.target_node_id)
        shape = graph.clips.get(eid) or geometries.get(eid)
        if shape and src is not None:
            d_first = haversine_km(src.latitude, src.longitude, *shape[0])
            d_last = haversine_km(src.latitude, src.longitude, *shape[-1])
            if d_last < d_first:
                shape = list(reversed(shape))
            for lat, lng in shape:
                push(lat, lng)
        else:
            for n in (src, tgt):
                if n is not None:
                    push(n.latitude, n.longitude)
    return out


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for x in items:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out
