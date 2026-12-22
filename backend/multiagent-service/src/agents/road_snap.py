"""Project a trip onto directed street shapes without changing the shared graph."""

from __future__ import annotations

import math
from collections import ChainMap, defaultdict
from copy import copy
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import TYPE_CHECKING

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import breadth_first_order, connected_components

from src.agents.routing import GraphNode, haversine_km
from src.road_rules.policy import TurnIndex

if TYPE_CHECKING:
    from src.agents.queue_overlay import QueueSnapshot
    from src.agents.routing import RoadGraph

Point = tuple[float, float]
Shape = list[Point]
_CELL = 0.001  # about 100 m in Taipei
_EPS = 1e-9


@dataclass(frozen=True, slots=True)
class Offset:
    point: Point
    segment: int
    fraction: float  # along the complete shape, not its chord


@dataclass(slots=True)
class Snap:
    point: Point
    node: int | None
    offsets: dict[int, Offset]


def locate(point: Point, shape: Shape) -> tuple[float, Offset]:
    """Nearest point on a small local polyline. Compute chainage in km."""
    lat, lon = point
    scale = math.cos(math.radians(lat))
    walked, best = 0.0, math.inf
    for i, (a, b) in enumerate(pairwise(shape)):
        dy, dx = b[0] - a[0], (b[1] - a[1]) * scale
        length = haversine_km(*a, *b)
        if length == 0:
            continue
        t = ((lat - a[0]) * dy + (lon - a[1]) * scale * dx) / (dy * dy + dx * dx)
        t = min(1.0, max(0.0, t))
        q = a[0] + t * dy, a[1] + t * (b[1] - a[1])
        distance = haversine_km(*point, *q)
        if distance < best:
            best, projection, segment, position = distance, q, i, walked + t * length
        walked += length
    if not walked:
        raise ValueError("zero length street geometry")
    return best, Offset(projection, segment, position / walked)


@dataclass(frozen=True, slots=True)
class MainNetwork:
    """The largest set of open roads that can all legally reach one another."""

    roads: frozenset[int]
    leaves: frozenset[int]  # these, plus roads from which they can be reached
    enters: frozenset[int]  # these, plus roads that can be reached from them


def main_network(graph: RoadGraph) -> MainNetwork | None:
    """None unless one component holds most open roads.

    Vertices are A* states, a directed road plus its turn history, because a
    gate or a ban separates two roads that share a node, and a longer ban
    depends on how the road was entered.
    """
    turns = graph.turns or TurnIndex()
    roads = [eid for eid in graph.edges if eid not in turns.closed]
    states = [(eid, turns.advance(0, eid)) for eid in roads]  # a trip starts without history
    index = {state: i for i, state in enumerate(states)}
    rows, cols = [], []
    for i, (eid, history) in enumerate(states):  # grows while it is walked
        for _, following, _ in graph.adjacency[graph.edges[eid].target_node_id]:
            state = following, turns.advance(history, following)
            if state[1] is None:
                continue
            if state not in index:
                index[state] = len(states)
                states.append(state)
            rows.append(i)
            cols.append(index[state])
    arcs = csr_matrix((np.ones(len(rows)), (rows, cols)), shape=(len(states), len(states)))
    _, labels = connected_components(arcs, directed=True, connection="strong")
    sizes = np.bincount(labels)
    if not sizes.size:
        return None
    largest = np.flatnonzero(labels == sizes.argmax())
    if 2 * len({states[i][0] for i in largest}) <= len(roads):
        return None

    def spread(matrix: csr_matrix) -> np.ndarray:
        return breadth_first_order(matrix, largest[0], directed=True, return_predecessors=False)

    leaves = frozenset(roads[i] for i in spread(arcs.T.tocsr()) if i < len(roads))
    enters = frozenset(states[i][0] for i in spread(arcs))
    return MainNetwork(leaves & enters, leaves, enters)


def _cells(lo: float, hi: float) -> range:
    return range(math.floor(lo / _CELL), math.floor(hi / _CELL) + 1)


class RoadIndex:
    """Immutable after load. Coincident overpasses never become neighbours."""

    def __init__(self, graph: RoadGraph, shapes: dict[int, Shape]):
        self._main: tuple[TurnIndex | None, MainNetwork | None] | None = None
        self.shapes: dict[int, Shape] = {}
        self.cells: dict[tuple[int, int], list[int]] = defaultdict(list)
        for eid, edge in graph.edges.items():
            a, b = edge.source_lat_lng, edge.target_lat_lng
            shape = shapes.get(eid) or [a, b]
            if shape[0] != a and haversine_km(*a, *shape[-1]) < haversine_km(*a, *shape[0]):
                shape = shape[::-1]
            self.shapes[eid] = shape
            covered = set()
            for (y1, x1), (y2, x2) in pairwise(shape):
                for y in _cells(min(y1, y2), max(y1, y2)):
                    for x in _cells(min(x1, x2), max(x1, x2)):
                        covered.add((y, x))
            for cell in covered:
                self.cells[cell].append(eid)

    def reconnect(
        self, graph: RoadGraph, points: tuple[Point, Point], pins: tuple[Snap, Snap], limit_km: float,
    ) -> tuple[Snap, Snap] | None:
        """Move an end that is cut off to the nearest road of the main network.

        For trips with no legal route only. An end that already connects in the
        direction of travel stays put, so None means that the lack of a route
        has another cause.
        """
        # A policy minute has one TurnIndex, shared by every request in it.
        if self._main is None or self._main[0] is not graph.turns:
            self._main = graph.turns, main_network(graph)
        main = self._main[1]
        if main is None:
            return None
        moved = []
        for point, pin, connected, beside in (
            (points[0], pins[0], main.leaves, graph.adjacency),
            (points[1], pins[1], main.enters, graph.reverse_adjacency),
        ):
            here = pin.offsets if pin.node is None else (eid for _, eid, _ in beside[pin.node])
            if any(eid in connected for eid in here):
                moved.append(pin)
            elif (found := self.nearest(graph, point, limit_km, main.roads)) is not None:
                moved.append(found)
            else:
                return None
        return None if moved == list(pins) else (moved[0], moved[1])

    def nearest(
        self, graph: RoadGraph, point: Point, limit_km: float, among: frozenset[int] | None = None,
    ) -> Snap | None:
        """`among` limits the choice of road; None allows every open road."""
        lat, lon = point
        closed = graph.turns.closed if graph.turns is not None else ()
        best = math.inf, math.inf
        seen = set()
        radius = min(limit_km, 0.025)
        while True:
            # Expand until every point that might be closer has been examined.
            dy = radius / 110
            dx = dy / max(0.01, math.cos(math.radians(abs(lat) + dy)))
            for y in _cells(lat - dy, lat + dy):
                for x in _cells(lon - dx, lon + dx):
                    for eid in self.cells.get((y, x), ()):
                        if eid in seen or eid in closed or (among is not None and eid not in among):
                            continue
                        seen.add(eid)
                        distance, offset = locate(point, self.shapes[eid])
                        # Stabilise ties between opposite directions.
                        key = round(distance, 10), eid
                        if key < best:
                            best, position = key, offset
            if best[0] <= radius:
                break
            if radius >= limit_km:
                return None
            radius = min(limit_km, radius * 2)

        eid = best[1]
        edge, shape = graph.edges[eid], self.shapes[eid]
        u, v = edge.source_node_id, edge.target_node_id
        if position.fraction <= _EPS:
            return Snap(shape[0], u, {})
        if position.fraction >= 1 - _EPS:
            return Snap(shape[-1], v, {})
        offsets = {eid: position}
        for target, reverse, _ in graph.adjacency[v]:
            if (target == u and reverse not in closed
                    and graph.edges[reverse].osm_way_id == edge.osm_way_id
                    and self.shapes[reverse] == shape[::-1]):
                offsets[reverse] = Offset(position.point, len(shape) - 2 - position.segment,
                                          1 - position.fraction)
        return Snap(position.point, None, offsets)


def project_trip(
    base: RoadGraph, snapshot: QueueSnapshot, start: Snap, end: Snap,
) -> tuple[RoadGraph, QueueSnapshot, int, int]:
    """Add start-only and end-only connectors; no transfer is possible at a pin.

    Every connector advances the real edge in the turn automaton. Travel time
    scales by length but a queue is charged *only* on reaching its stop line.
    """
    if start.node is not None and end.node is not None:
        return base, snapshot, start.node, end.node

    graph = copy(base)
    graph.nodes = ChainMap({}, base.nodes)
    graph.edges = ChainMap({}, base.edges)
    graph.adjacency = ChainMap({}, base.adjacency)
    graph.actual_ids, graph.intervals, graph.clips = {}, {}, {}
    delays = {}

    def anchor(snap: Snap, index: int) -> int:
        if snap.node is not None:
            return snap.node
        graph.nodes[index] = GraphNode(index, *snap.point)
        graph.adjacency[index] = []
        return index

    def connect(u: int, v: int, eid: int, lo: Offset | None, hi: Offset | None) -> None:
        edge, shape = base.edges[eid], base.roads.shapes[eid]
        left = lo or Offset(shape[0], 0, 0.0)
        right = hi or Offset(shape[-1], len(shape) - 2, 1.0)
        ratio = right.fraction - left.fraction
        key = -1 - len(graph.actual_ids)
        graph.actual_ids[key] = eid
        graph.intervals[key] = left.fraction, right.fraction
        graph.clips[key] = [left.point, *shape[left.segment + 1:right.segment + 1], right.point]
        part = replace(edge, id=key, source_node_id=u, target_node_id=v,
                       length_km=edge.length_km * ratio,
                       source_lat_lng=left.point, target_lat_lng=right.point)
        graph.edges[key] = part
        queue = snapshot.edges.get(eid)
        cost = (queue.base_hours if queue else base.get_weight(eid)) * ratio
        if queue is not None and hi is None:
            delays[key] = replace(queue, base_hours=cost)
            cost += queue.penalty_hours
        graph._note_speed(part, cost)
        graph.adjacency[u] = [*graph.adjacency[u], (v, key, cost)]

    a, b = anchor(start, -1), anchor(end, -2)
    for eid, lo in start.offsets.items():
        connect(a, base.edges[eid].target_node_id, eid, lo, None)
        hi = end.offsets.get(eid)
        if hi is not None:
            if abs(hi.fraction - lo.fraction) <= _EPS:
                return graph, snapshot, a, a
            if lo.fraction < hi.fraction:
                connect(a, b, eid, lo, hi)
    for eid, hi in end.offsets.items():
        connect(base.edges[eid].source_node_id, b, eid, None, hi)
    return graph, replace(snapshot, edges=ChainMap(delays, snapshot.edges)), a, b


def passes_camera(graph: RoadGraph, eid: int, camera: dict) -> bool:
    if eid not in graph.intervals:
        return True
    point = camera["latitude"], camera["longitude"]
    _, position = locate(point, graph.roads.shapes[graph.physical(eid)])
    lo, hi = graph.intervals[eid]
    return lo - _EPS <= position.fraction <= hi + _EPS
