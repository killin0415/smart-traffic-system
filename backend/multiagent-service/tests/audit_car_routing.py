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
from src.road_rules.profile import allows_car, barrier_blocks, car_restriction
from src.road_rules.schedule import TAIPEI
from tests.queue_samples import NOW, event

MONDAY = datetime(2026, 12, 21, tzinfo=TAIPEI)
START = MONDAY.replace(hour=9)
DEMO = (25.038015993183567, 121.54372215270996, 25.042992848143893, 121.54998779296875)
SAMPLES = {
    "west": (25.048, 121.517, 25.0364, 121.5022),
    "east": (25.0329, 121.5637, 25.0479, 121.5778),
    "north": (25.052, 121.54, 25.076, 121.571),
    "nangang": (25.0427, 121.607, 25.053, 121.586),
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

    checked = 0
    for record in doc["relations"]:
        if not record["reason"].startswith("directed movement"):
            continue  # broken/ambiguous source data is separately tallied
        parts = defaultdict(list)
        for typ, ref, role in record["members"]:
            parts[role, typ].append(ref)
        via = parts["via", "w"]
        junctions = {nodes[n] for n in parts["via", "n"]}
        for kind, actual in record["bans"].items():
            # Enumerate legal contiguous runs of each via ID by advancing
            # through the ordered member list directly in the DB adjacency.
            movements = set()
            stack = [((eid,), 0) for wid in parts["from", "w"] for eid in by_way[wid]
                     if not junctions or graph.edges[eid].target_node_id in junctions]
            while stack:
                path, count = stack.pop()
                for eid in successors(path):
                    edge = graph.edges[eid]
                    if count == len(via) and edge.osm_way_id in parts["to", "w"]:
                        entry = graph.edges[path[0]]
                        if not via and entry.osm_way_id == edge.osm_way_id:
                            back = (edge.target_node_id == entry.source_node_id and
                                    forward[path[0]] != forward[eid])
                            if back != kind.endswith("u_turn"):
                                continue
                        movements.add((*path, eid))
                    if eid in path:
                        continue
                    if count < len(via) and via[count] == edge.osm_way_id:
                        stack.append(((*path, eid), count + 1))
                    if count and via[count - 1] == edge.osm_way_id and forward[eid] == forward[path[-1]]:
                        stack.append(((*path, eid), count))
            expected = movements
            if kind.startswith("only_"):
                prefixes = {p[:i] for p in movements for i in range(1, len(p) + 1)}
                expected = {(*prefix, e) for prefix in prefixes - movements for e in successors(prefix)
                            if (*prefix, e) not in prefixes}
            assert set(map(tuple, actual)) == expected, (record["id"], kind, expected, actual)
        checked += 1
    print("Independently matched directed relations:", checked)


class Oracle:
    """Use explicit tuples, not the production automaton or its suffix links."""

    def __init__(self, doc):
        self.doc = doc
        self.static = list(map(tuple, doc["barriers"]))
        self.timed = []
        for row in doc["relations"]:
            rule = car_restriction(row["tags"])
            if rule.window or rule.overrides:
                self.timed.append((rule, row["bans"]))
            else:
                for paths in row["bans"].values():
                    self.static.extend(map(tuple, paths))

    def at(self, when):
        blocked = set(self.static)
        for rule, groups in self.timed:
            for kind in rule.active_kinds(when):
                blocked.update(map(tuple, groups.get(kind, ())))
        for tags, movements in self.doc.get("timed_barriers", ()):
            if barrier_blocks(tags, when):
                blocked.update(map(tuple, movements))
        closed = {eid for eid, tags, fwd in self.doc["timed"] if not allows_car(tags, fwd, when)}
        return blocked, closed


def check_minutes(graph, oracle, weekly):
    minutes = range(7 * 1440) if weekly else (0, 419, 420, 539, 540, 1020, 1140, 8700)
    tested = 0
    for minute in minutes:
        when = MONDAY + timedelta(minutes=minute)
        turns = graph.policy.at(when)
        blocked, closed = oracle.at(when)
        assert turns.closed == closed, when
        for path in blocked:
            assert not turns.permits(path), (when, path)
        tested += len(blocked)
    print("Minutes, explicit active path checks:", len(minutes), tested)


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
