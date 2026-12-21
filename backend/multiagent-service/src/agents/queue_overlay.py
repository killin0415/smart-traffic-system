"""Match directed approaches and overlay queue delay on the VD travel time."""

from __future__ import annotations

import asyncio
import logging
import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType
from typing import TYPE_CHECKING

from src.agents import routing
from src.agents.queue_event import QueueEvent, TrafficLevel

if TYPE_CHECKING:
    from src.agents.weight_provider import WeightProvider

logger = logging.getLogger(__name__)
QUEUE_SNAP_RADIUS_M = 60
BEARING_TOLERANCE_DEG = 35
MAX_CLOCK_SKEW_S = 5
_CYCLE_FRACTION: dict[TrafficLevel | None, float] = {
    None: 0,
    "light": 0,
    "moderate": 0.25,
    "heavy": 1,
}


def _bearing(source: routing.GraphNode, target: routing.GraphNode) -> float:
    a, b = math.radians(source.latitude), math.radians(target.latitude)
    delta = math.radians(target.longitude - source.longitude)
    east = math.sin(delta) * math.cos(b)
    north = math.cos(a) * math.sin(b) - math.sin(a) * math.cos(b) * math.cos(delta)
    return math.degrees(math.atan2(east, north)) % 360


def match_approaches(
    graph: routing.RoadGraph, lat: float, lng: float, bearing: float
) -> tuple[int | None, dict[int, float]]:
    """Return the selected intersection and inbound edge IDs with their true bearings."""
    candidates = []
    for node in graph.nodes.values():
        if abs(node.latitude - lat) > QUEUE_SNAP_RADIUS_M / 110_000:
            continue
        distance = routing.haversine_km(lat, lng, node.latitude, node.longitude) * 1000
        if distance <= QUEUE_SNAP_RADIUS_M:
            candidates.append((not node.has_signal, distance, node.id))
    if not candidates:
        return None, {}
    node_id = min(candidates)[2]
    target = graph.nodes[node_id]
    entries = {}
    for source_id, edge_id, _ in graph.reverse_adjacency.get(node_id, ()):
        source = graph.nodes[source_id]
        if graph.roads is not None:
            # A long curved way may start in a completely different direction.
            # Match the approach at the stop line, skipping repeated vertices.
            shape = graph.roads.shapes[edge_id]
            previous = next((p for p in reversed(shape) if p != shape[-1]), None)
            if previous is not None:
                source = routing.GraphNode(source_id, *previous)
        if (source.latitude, source.longitude) == (target.latitude, target.longitude):
            continue  # coincident endpoints have no direction
        heading = _bearing(source, target)
        if abs((heading - bearing + 180) % 360 - 180) <= BEARING_TOLERANCE_DEG:
            entries[edge_id] = heading
    return node_id, entries


@dataclass(frozen=True)
class EdgeDelay:
    base_hours: float
    penalty_hours: float
    camera_ids: tuple[str, ...]
    winner_id: str | None


@dataclass(frozen=True)
class QueueSnapshot:
    edges: Mapping[int, EdgeDelay]
    cameras: Mapping[str, QueueEvent]

    def delay_hours(self, edge_ids: list[int]) -> float:
        return math.fsum(self.edges[e].penalty_hours for e in edge_ids if e in self.edges)


EMPTY_SNAPSHOT = QueueSnapshot(MappingProxyType({}), MappingProxyType({}))


def _positive(name: str, default: float) -> float:
    value = float(os.getenv(name, default))
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")
    return value


def _site(event: QueueEvent) -> tuple[float, float, float]:
    return event.latitude, event.longitude, event.approach_bearing_deg


def _utcnow():
    return datetime.now(UTC)


class QueueAwareWeightProvider:
    """All mutations are synchronous on the same event loop as A* and VD apply."""

    def __init__(self, inner: WeightProvider, graph: routing.RoadGraph, *, clock=_utcnow):
        self.inner, self.graph, self._clock = inner, graph, clock
        self.stale_s = _positive("QUEUE_STALE_S", 300)
        self.penalty_cycles = _positive("QUEUE_PENALTY_CYCLES", 1)
        self.default_cycle_s = _positive("QUEUE_DEFAULT_CYCLE_S", 120)
        self._latest: dict[str, QueueEvent] = {}
        self._approaches: dict[str, tuple[int, ...]] = {}
        self._cameras: dict[int, set[str]] = {}
        self._base: dict[int, float] = {}
        self._edges: dict[int, EdgeDelay] = {}

    async def rebuild(self, session_factory) -> None:
        await self.inner.rebuild(session_factory)

    def get_speed(self, edge):
        return self.inner.get_speed(edge)

    def apply_to_graph(self, graph: routing.RoadGraph) -> None:
        if graph is not self.graph:
            raise ValueError("queue overlay belongs to a different road graph")
        self.inner.apply_to_graph(graph)
        # Only the wrapped provider and the first mapping can establish a base.
        for eid in self._base:
            self._base[eid] = graph.get_weight(eid)
            self._update(eid)

    def _map(self, event: QueueEvent) -> None:
        cid = event.camera_id
        _, entries = match_approaches(
            self.graph, event.latitude, event.longitude, event.approach_bearing_deg
        )
        if not entries:
            logger.warning("No matching inbound edge for camera_id=%s", cid)
        self._approaches[cid] = tuple(entries)
        for eid in entries:
            if eid not in self._base:
                self._base[eid] = self.graph.get_weight(eid)
            self._cameras.setdefault(eid, set()).add(cid)

    def _unmap(self, cid: str) -> None:
        """Leave the old approaches; other cameras there keep their delay."""
        for eid in self._approaches.pop(cid, ()):
            self._cameras[eid].discard(cid)
            self._update(eid)

    def _update(self, eid: int) -> None:
        penalty, winner = 0.0, None
        ids = tuple(sorted(self._cameras[eid]))
        for cid in ids:
            event = self._latest[cid]
            cycle_s = event.cycle_length_s or self.default_cycle_s
            delay = cycle_s * _CYCLE_FRACTION[event.traffic_level] * self.penalty_cycles / 3600
            if delay > penalty:  # sorted IDs: first camera wins ties
                penalty, winner = delay, cid
        self._edges[eid] = EdgeDelay(self._base[eid], penalty, ids, winner)
        self.graph.update_weight(eid, self._base[eid] + penalty)

    def handle_event(self, event: QueueEvent) -> None:
        cid = event.camera_id
        previous = self._latest.get(cid)
        if previous is not None and event.instant <= previous.instant:
            return
        age_s = (self._clock() - event.instant).total_seconds()
        if age_s < -MAX_CLOCK_SKEW_S:
            # Do not advance the per-camera watermark past genuine future
            # observations: a bad clock would otherwise suppress even offline.
            logger.warning("camera_id=%s: observed_at is %.2fs in the future", cid, -age_s)
            return
        if age_s > self.stale_s:
            return
        if previous is not None and _site(previous) != _site(event):
            # Recalibration restarts only cctv-service, not this process.
            self._unmap(cid)
        if cid not in self._approaches:
            self._map(event)
        self._latest[cid] = event
        for eid in self._approaches[cid]:
            self._update(eid)

    def expire_stale(self, now: datetime | None = None) -> None:
        now = now or self._clock()
        changed = set()
        for cid, event in self._latest.items():
            if (
                event.state in ("offline", "stale")
                or (now - event.instant).total_seconds() <= self.stale_s
            ):
                continue
            # Preserve the watermark even when the display and delay are cleared.
            self._latest[cid] = event.model_copy(
                update={
                    "state": "stale",
                    "cycles": (),
                    "snapshot_url": None,
                    "consecutive_uncleared": 0,
                    "cycle_length_s": None,
                }
            )
            changed.update(self._approaches[cid])
        for eid in changed:
            self._update(eid)

    def snapshot(self) -> QueueSnapshot:
        if not self._edges:
            return EMPTY_SNAPSHOT
        cameras = {
            cid: self._latest[cid].model_copy(deep=True)
            for cid, edges in self._approaches.items()
            if edges
        }
        return QueueSnapshot(MappingProxyType(self._edges.copy()), MappingProxyType(cameras))


async def run_periodic_queue_expiry(provider: QueueAwareWeightProvider, interval_s: float = 30):
    while True:
        await asyncio.sleep(interval_s)
        try:
            provider.expire_stale()
        except Exception:
            logger.exception("Queue expiry failed; continuing at next interval")
