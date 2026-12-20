"""Read-only acceptance audit for the bundled Taipei snapshot (not a CI fixture).

See references/car-routing-acceptance.md for the unfiltered regional XML and
test DB setup. Use ordinary, non-optimised Python so failed assertions stop QA.
"""
from __future__ import annotations

import argparse
import asyncio
import heapq
import math
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from time import perf_counter
from xml.etree import ElementTree

from sqlalchemy import text

from src.agents.queue_event import QueueEvent
from src.agents.queue_overlay import QueueAwareWeightProvider
from src.agents.road_snap import project_trip
from src.agents.routing import RoadGraph, astar, plan_optimal_route
from src.agents.weight_provider import TaipeiWeightProvider
from src.db import async_session, engine
from src.road_rules.profile import car_restriction
from src.road_rules.schedule import TAIPEI
from tests.audit_car_calendar import ALL, road, turn
from tests.queue_samples import NOW, event

MONDAY = datetime(2026, 12, 21, tzinfo=TAIPEI)
START = MONDAY.replace(hour=9)
DEMO = (25.038015993183567, 121.54372215270996, 25.042992848143893, 121.54998779296875)
SAMPLES = {
    "west": (25.048, 121.517, 25.0364, 121.5022),
    "east": (25.0329, 121.5637, 25.0479, 121.5778),
    "north": (25.052, 121.54, 25.076, 121.571),
    "nangang": (25.0427, 121.607, 25.053, 121.586),
    "direct": (25.04055534, 121.54804781, 25.04056866, 121.54723619),
    # Place both pins inside the approach/exit pair. A virtual connector
    # must not permit the direct turn, nor disable an unrelated straight.
    "left-zx": (25.04152607336298, 121.54568081316259, 25.0415874, 121.5461406),
    "left-gl": (25.0385914, 121.49713885, 25.03851, 121.4971485),
    "left-dh": (25.0415346, 121.5486164, 25.041462, 121.5487459),
    "straight-dh": (25.0415346, 121.5486164, 25.04100629871031, 121.54861361399074),
    "gate": (25.0874, 121.525, 25.0984, 121.5492),
}


def check_source(doc, xml: Path):
    """Compare tags and ordered members as well as the pre-filter ID set."""
    original = {}
    for _, r in ElementTree.iterparse(xml):
        if r.tag != "relation":
            continue
        tags = {t.get("k"): t.get("v") for t in r.findall("tag")}
        if (tags.get("type", "").split(":")[0] == "restriction" or
                any(key.split(":")[0] == "restriction" for key in tags)):
            rid = int(r.get("id"))
            assert rid not in original, rid
            original[rid] = (tags, [[m.get("type")[0], int(m.get("ref")), m.get("role", "")]
                                    for m in r.findall("member")])
        r.clear()
    assert sorted(original) == doc["inventory"]
    for row in doc["relations"]:
        assert original[row["id"]] == (row["tags"], row["members"]), row["id"]
    print("Raw ID, tag and member matches:", len(original))


async def check_movements(db, graph, doc):
    """Re-enumerate complete directed relations from DB topology, without the compiler."""
    nodes = dict((await db.execute(text("SELECT osm_node_id,id FROM traffic_node"))).all())
    forward = dict((await db.execute(text("SELECT id,osm_forward FROM traffic_edge"))).all())
    by_way = defaultdict(list)
    for eid, edge in graph.edges.items():
        by_way[edge.osm_way_id].append(eid)

    def successors(path):
        return [eid for _, eid, _ in graph.adjacency[graph.edges[path[-1]].target_node_id]]

    checked = Counter()
    by_id = {}
    for record in doc["relations"]:
        kind, _ = turn(record["tags"])
        rid = record["id"]
        assert (kind is None) == (record["status"] == "exempt"), rid
        assert not record["bans"] or set(record["bans"]) == {kind}, rid
        if kind is None:
            checked["exempt"] += 1
            continue
        parts = defaultdict(list)
        for typ, ref, role in record["members"]:
            parts[role, typ].append(ref)
        via = parts["via", "w"]
        junctions = {nodes.get(n) for n in parts["via", "n"]}
        entries, exits = parts["from", "w"], parts["to", "w"]
        # A composite no_* relation may have a separate arm with no via or
        # just a subset of the listed vias. Enumerate every connected arm,
        # even if a different arm already has a published ban.
        mixed = (kind.startswith("no_") and
                 (len(junctions) > 1 or len(entries) > 1 and kind != "no_entry"
                  or len(exits) > 1 and kind != "no_exit"))
        movements = set()
        stack = [((eid,), 0) for wid in entries for eid in by_way[wid]
                 if via or not junctions or graph.edges[eid].target_node_id in junctions]
        while stack:
            path, count = stack.pop()
            for eid in successors(path):
                edge = graph.edges[eid]
                if (mixed or count == len(via)) and edge.osm_way_id in exits:
                    entry = graph.edges[path[0]]
                    if len(path) == 1 and entry.osm_way_id == edge.osm_way_id:
                        back = (edge.target_node_id == entry.source_node_id and
                                forward[path[0]] != forward[eid])
                        if back != kind.endswith("u_turn"):
                            continue
                    movements.add((*path, eid))
                if eid in path:
                    continue
                for pos in range(count, len(via) if mixed else min(count + 1, len(via))):
                    if via[pos] == edge.osm_way_id:
                        stack.append(((*path, eid), pos + 1))
                if count and via[count - 1] == edge.osm_way_id and forward[eid] == forward[path[-1]]:
                    stack.append(((*path, eid), count))
        expected = movements
        if kind.startswith("only_"):
            prefixes = {p[:i] for p in movements for i in range(1, len(p) + 1)}
            expected = {(*prefix, e) for prefix in prefixes - movements for e in successors(prefix)
                        if (*prefix, e) not in prefixes}
        actual = set(map(tuple, record["bans"].get(kind, [])))
        by_id[rid] = {tuple(graph.edges[e].osm_way_id for e in path) for path in actual}
        assert expected <= actual, (rid, kind, expected - actual)
        if record["reason"].startswith("directed movement"):
            assert expected == actual and expected, (rid, kind, expected, actual)
            checked["complete"] += 1
        elif expected:
            assert record["status"] == "guarded", rid
            checked["composite or nonstandard"] += 1
        elif actual:
            assert record["status"] == "guarded" and not movements, rid
            checked["quarantined"] += 1
        else:
            assert record["status"] == "unreachable", rid
            checked["unreachable"] += 1
    assert sum(checked.values()) == len(doc["inventory"])
    # Known examples are identified by persistent source way IDs, not edge IDs.
    assert (1530344847, 289609876) in by_id[13549963]
    assert (52798060, 1012095402, 229842085) in by_id[13549963]
    assert (324741385, 506322872) in by_id[7512765]
    assert (324741385, 506322871) not in by_id[7512765]  # straight on Dunhua S Rd
    assert (374332378, 374332374, 374332382) in by_id[5567747]
    assert (311138396, 769378425) in by_id[7387570]
    assert by_way[1371014520] and by_way[1553773613]  # general lanes beside a dedicated one
    for wid in (339181257, 308978044, 1540922596, 1540903853, 1540942757, 1270299929,
                256161772, 592558648, 505460019, 1103367105, 1103488001, 911132810):
        assert not by_way[wid], wid  # 1 m, car wash/fuel, hiking or motorcycle-only
    print("Topology and vehicle audit:", dict(checked))


class Oracle:
    """Raw tag calendars and explicit tuples, not the production automaton."""

    def __init__(self, doc):
        assert not doc["timed_barriers"], "new gate calendars need an independent check"
        self.static = set(map(tuple, doc["barriers"]))
        self.timed = []
        self.calendars = set()
        for row in doc["relations"]:
            kind, mask = turn(row["tags"])
            rule = car_restriction(row["tags"])
            assert rule.kinds == ({kind} if kind else set()), row["id"]
            if rule.window or rule.overrides:
                self.calendars.add((rule, kind, mask))
            else:
                assert mask == (ALL if kind else 0), row["id"]
            paths = set(map(tuple, row["bans"].get(kind, [])))
            if mask == ALL:
                self.static.update(paths)
            else:
                self.timed.append((mask, paths))
        self.roads = {eid: road(tags, fwd) for eid, tags, fwd in doc["timed"]}

    def at(self, when):
        minute = 1440 * when.weekday() + when.hour * 60 + when.minute
        bit = 1 << minute
        for rule, kind, mask in self.calendars:
            assert rule.active_kinds(when) == ({kind} if mask & bit else set()), (when, rule)
        blocked = self.static.copy()
        for mask, paths in self.timed:
            if mask & bit:
                blocked.update(paths)
        return blocked, {eid for eid, mask in self.roads.items() if mask & bit}


def check_minutes(graph, oracle, weekly):
    minutes = range(7 * 1440) if weekly else (0, 419, 420, 539, 540, 1020, 1140, 8700)
    tested = released = 0
    timed = {p for _, paths in oracle.timed for p in paths}
    for minute in minutes:
        when = MONDAY + timedelta(minutes=minute)
        turns = graph.policy.at(when)
        blocked, closed = oracle.at(when)
        assert turns.closed == closed, (when, turns.closed ^ closed)
        for path in blocked:
            assert not turns.permits(path), (when, path)
        for path in timed - blocked:
            if closed.intersection(path):
                continue
            if any(path[i:j] in blocked for i in range(len(path)) for j in range(i + 2, len(path) + 1)):
                continue  # an overlapping independent ban is still active
            assert turns.permits(path), (when, path)
            released += 1
        tested += len(blocked)
    print("Minutes, active path and expired ban checks:", len(minutes), tested, released)


def dijkstra(graph, start, end, blocked, closed):
    """Whole graph, no bbox, no heuristic. Keep only a relevant literal suffix."""
    by_last = defaultdict(list)
    prefixes = {()}
    for path in blocked:
        by_last[path[-1]].append(path)
        prefixes.update(path[:i] for i in range(1, len(path)))
    queue = [(0.0, start, ())]
    best = {(start, ()): 0.0}
    while queue:
        cost, node, history = heapq.heappop(queue)
        if cost != best[node, history]:
            continue
        if node == end:
            return cost
        for v, eid, hours in graph.adjacency[node]:
            road = graph.physical(eid)
            tail = history + (road,)
            if road in closed or any(tail[-len(p):] == p for p in by_last.get(road, ())):
                continue
            while tail not in prefixes:
                tail = tail[1:]
            updated = cost + hours + (20 / 3600 if v != end and graph.nodes[v].has_signal else 0)
            if updated < best.get((v, tail), math.inf):
                best[v, tail] = updated
                heapq.heappush(queue, (updated, v, tail))
    return None


async def check_trip(db, graph, provider, rules, name, coordinates):
    blocked, closed = rules
    start, end = [graph.roads.nearest(graph, point, 2) for point in (coordinates[:2], coordinates[2:])]
    assert start and end
    view, _, a, b = project_trip(graph, provider.snapshot(), start, end)
    expected = dijkstra(view, a, b, blocked, closed)
    result = astar(view, a, b)
    t = perf_counter()
    response = await plan_optimal_route(db, graph, provider, *coordinates)
    elapsed = perf_counter() - t
    routes = response["routes"]
    if expected is None:
        assert name == "gate" and not routes and result is None and "no path" in response["error"]
        print(name, "no legal path", round(elapsed, 3), "s")
        return
    assert result is not None and math.isclose(result[2], expected, abs_tol=1e-10)
    assert routes and routes[0]["estimated_time_min"] == round(expected * 60, 2), name
    if name == "direct":
        assert len(routes) == 1 and len(routes[0]["edges"]) == 1
    if name.startswith("left-"):
        assert all(len(item["edges"]) > 2 for item in routes)
    if name == "straight-dh":
        assert [graph.edges[e].osm_way_id for e in routes[0]["edges"]] == [324741385, 506322871]
    for item in routes:
        timing = item["time_breakdown"]
        assert timing["signal_seconds"] == timing["signal_count"] * 20
        seconds = sum(timing[key] for key in ("driving_seconds", "signal_seconds", "queue_seconds"))
        assert abs(item["estimated_time_min"] * 60 - seconds) <= 0.302
        assert all(n in graph.nodes for n in item["path"])
    baseline = response.get("queue_baseline")
    for item in routes + ([baseline] if baseline else []):
        edges = item["edges"]
        assert list(start.point) == item["polyline"][0] and list(end.point) == item["polyline"][-1]
        assert not set(edges).intersection(closed) and all(e in graph.edges for e in edges)
        for i in range(len(edges)):
            for path in blocked:
                assert tuple(edges[i:i + len(path)]) != path, (name, path)
    best = routes[0]
    print(name, len(routes), "routes;", best["distance_km"], "km;", round(expected * 3600, 3),
          "s;", best["time_breakdown"], "query", round(elapsed, 3), "s")
    return response


async def run(args):
    async with async_session() as db:
        t = perf_counter()
        graph = await RoadGraph.from_db(db)
        print("Graph:", len(graph.nodes), len(graph.edges), "loaded in", round(perf_counter() - t, 3), "s")
        doc = (await db.execute(text("SELECT rules FROM verified_car_policy"))).scalar_one()
        print("Inventory:", len(doc["inventory"]), Counter(r["status"] for r in doc["relations"]))
        if args.inventory:
            check_source(doc, args.inventory)
        await check_movements(db, graph, doc)
        oracle = Oracle(doc)
        graph.turns = graph.policy.at(START)
        rules = oracle.at(START)
        ban = next(r for r in doc["relations"] if r["id"] == 7385091)
        for pair in ban["bans"]["no_left_turn"]:
            assert not graph.turns.permits(pair)
        # No live readings: use the snapshot's per-road calibrated fallback.
        base = TaipeiWeightProvider()
        base.apply_to_graph(graph)
        provider = QueueAwareWeightProvider(base, graph, clock=lambda: NOW)
        for name, coords in SAMPLES.items():
            await check_trip(db, graph, provider, rules, name, coords)
        for queue, penalty in ((1, 0), (4, 30), (8, 120)):
            provider.handle_event(QueueEvent.model_validate(event(
                state="clear", queued=queue, at=NOW - timedelta(seconds=10-queue),
                latitude=25.0380353, longitude=121.5434733, approach_bearing_deg=275.22,
            )))
            response = await check_trip(db, graph, provider, rules, f"demo-{queue}", DEMO)
            best = response["routes"][0]
            assert best["road_names"][0] == "仁愛路三段" and best["road_names"][-1] == "敦化南路一段177巷"
            assert best["polyline"][1][1] < best["polyline"][0][1]
            baseline = response.get("queue_baseline")
            affected = baseline or best
            assert sum(c["penalty_seconds"] for c in affected["queue_cameras"]) == penalty
            if penalty:
                print("original with queue:", baseline["estimated_time_min"], "min; bypass:", baseline["rerouted"])
            if queue == 1:
                for eid, nid in zip(best["edges"], best["path"][1:-1]):
                    point = graph.nodes[nid]
                    if point.has_signal:
                        print("signal:", eid, graph.edges[eid].road_name, point.latitude, point.longitude)
    check_minutes(graph, oracle, args.week)
    await engine.dispose()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run the acceptance check without -O")
    parser = argparse.ArgumentParser()
    parser.add_argument("--inventory", type=Path, help="unfiltered osmium cat -t relation XML")
    parser.add_argument("--week", action="store_true", help="check all 10,080 local minutes")
    asyncio.run(run(parser.parse_args()))
