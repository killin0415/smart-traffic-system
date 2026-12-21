"""Build the car topology on OSM IDs, never proximity or road names.

Only the importer needs these objects. Each directed arc retains its OSM way
and its full ordered node list until the policy and geometry are persisted.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import BinaryIO
from xml.etree import ElementTree as ET

from .profile import allows_car, barrier_blocks, timed_access

Point = tuple[float, float]
Member = tuple[str, int, str]


@dataclass(slots=True)
class Relation:
    id: int
    tags: dict[str, str]
    members: list[Member]


@dataclass(slots=True)
class Way:
    nodes: tuple[int, ...]
    tags: dict[str, str]


@dataclass
class MapData:
    points: dict[int, Point] = field(default_factory=dict)
    ways: dict[int, Way] = field(default_factory=dict)
    barriers: set[int] = field(default_factory=set)
    timed_barriers: dict[int, dict[str, str]] = field(default_factory=dict)
    signals: set[Point] = field(default_factory=set)
    signal_nodes: set[int] = field(default_factory=set)
    relations: list[Relation] = field(default_factory=list)


@dataclass(slots=True)
class Arc:
    id: int
    way: int
    nodes: tuple[int, ...]
    forward: bool
    oneway: bool

    @property
    def source(self) -> int:
        return self.nodes[0]

    @property
    def target(self) -> int:
        return self.nodes[-1]


@dataclass
class CarGraph(MapData):
    edges: dict[int, Arc] = field(default_factory=dict)
    by_way: dict[int, list[int]] = field(default_factory=lambda: defaultdict(list))
    outgoing: dict[int, list[int]] = field(default_factory=lambda: defaultdict(list))
    incoming: dict[int, list[int]] = field(default_factory=lambda: defaultdict(list))
    timed: dict[int, tuple[dict[str, str], bool]] = field(default_factory=dict)


def _is_restriction(tags: dict[str, str]) -> bool:
    return (tags.get("type", "").split(":")[0] == "restriction"
            or any(k.split(":")[0] == "restriction" for k in tags))


def read_osm(stream: BinaryIO) -> MapData:
    """Read osmium-produced XML, discarding each primitive after processing."""
    data = MapData()
    events = ET.iterparse(stream, events=("start", "end"))
    _, root = next(events)
    for event, elem in events:
        if event != "end" or elem.tag not in ("node", "way", "relation"):
            continue
        ident = int(elem.attrib["id"])
        tags = {t.attrib["k"]: t.attrib["v"] for t in elem.iterfind("tag")}
        if elem.tag == "node":
            point = float(elem.attrib["lat"]), float(elem.attrib["lon"])
            data.points[ident] = point
            if tags.get("highway") == "traffic_signals":
                data.signals.add(point)
                data.signal_nodes.add(ident)
            if tags and barrier_blocks(tags):
                if timed_access(tags):
                    data.timed_barriers[ident] = tags
                else:
                    data.barriers.add(ident)
        elif elem.tag == "way":
            refs = tuple(int(t.attrib["ref"]) for t in elem.iterfind("nd"))
            data.ways[ident] = Way(refs, tags)
        elif _is_restriction(tags):
            data.relations.append(Relation(ident, tags, [
                (m.attrib["type"][0], int(m.attrib["ref"]), m.get("role", ""))
                for m in elem.iterfind("member")
            ]))
        root.clear()
    return data


def _parts(refs: tuple[int, ...], cuts: set[int]):
    start = 0
    for i in range(1, len(refs)):
        if i < len(refs) - 1 and refs[i] not in cuts:
            continue
        if refs[i] != refs[start]:
            yield refs[start:i + 1]
        elif i > start + 1:
            # A closed way (e.g. a roundabout with one junction) needs another
            # boundary. Never drop the entire ring as a self-loop.
            mid = (start + i) // 2
            yield refs[start:mid + 1]
            yield refs[mid:i + 1]
        start = i


def _preserve_signals(data: MapData, refs: tuple[int, ...], cuts: set[int]):
    """Retain mid-block signals otherwise outside the importer's 30 m match.

    Suppress an extra cut next to an existing endpoint. Only the actual OSM
    signal node, never an unrelated point at the same coordinates, can split.
    """
    for part in _parts(refs, cuts):
        start = 0
        for i, nid in enumerate(part[1:-1], 1):
            if nid not in data.signal_nodes:
                continue
            lat, lon = data.points[nid]
            metres = 111_320 * math.cos(math.radians(lat))
            if any(math.hypot((y - lat) * 110_800, (x - lon) * metres) <= 30
                   for y, x in (data.points[part[start]], data.points[part[-1]])):
                continue
            yield part[start:i + 1]
            start = i
        yield part[start:]


def build_graph(data: MapData) -> CarGraph:
    graph = CarGraph(**vars(data))
    directions = {}
    visits = Counter()
    for wid, way in data.ways.items():
        allowed = tuple(f for f in (True, False) if allows_car(way.tags, f))
        if allowed:
            directions[wid] = allowed
            visits.update(way.nodes)
    cuts = {nid for nid, count in visits.items() if count > 1} | data.barriers
    cuts.update(data.timed_barriers)
    cuts.update(ref for r in data.relations for typ, ref, _ in r.members if typ == "n")
    for wid, allowed in sorted(directions.items()):
        way = data.ways[wid]
        if any(n not in graph.points for n in way.nodes):
            raise ValueError(f"incomplete car way {wid}; use complete_ways")
        timed = timed_access(way.tags)
        for part in _preserve_signals(data, way.nodes, cuts):
            if all(graph.points[n] == graph.points[part[0]] for n in part):
                continue  # collapsed, not a movement
            for forward in allowed:
                eid = len(graph.edges) + 1
                arc = Arc(eid, wid, part if forward else part[::-1], forward, len(allowed) == 1)
                graph.edges[eid] = arc
                graph.by_way[wid].append(eid)
                graph.outgoing[arc.source].append(eid)
                graph.incoming[arc.target].append(eid)
                if timed:
                    graph.timed[eid] = (way.tags, forward)
    return graph
