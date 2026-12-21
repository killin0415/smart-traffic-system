"""Compile OSM manoeuvres to *forbidden directed edge sequences*.

A relation does not close a street. It describes a movement, including the
way the driver arrived. Only-turns also constrain exits on every via way.
"""
from __future__ import annotations

from collections import defaultdict
from itertools import pairwise, product

from .osm_graph import CarGraph, Relation
from .profile import car_restriction

KINDS = {mode + turn for mode in ("no_", "only_")
         for turn in ("left_turn", "right_turn", "straight_on", "u_turn")}
KINDS.update(("no_entry", "no_exit"))

Path = tuple[int, ...]


def _follow(graph: CarGraph, path: Path, way: int):
    """All nonempty contiguous prefixes of one directed via way.

    The next way can meet this one at an interior junction. A way may split
    at multiple intersections, and a roundabout may wrap past its first node.
    """
    stack = [path]
    while stack:
        current = stack.pop()
        node = graph.edges[current[-1]].target
        for eid in graph.outgoing.get(node, ()):
            edge = graph.edges[eid]
            if edge.way != way or eid in current:
                continue
            if current != path and edge.forward != graph.edges[current[-1]].forward:
                continue
            longer = (*current, eid)
            yield longer
            stack.append(longer)


def _movements(graph: CarGraph, sources: set[int], targets: set[int],
               via: list[int], junctions: set[int], kind: str, *, branches: bool = False) -> set[Path]:
    paths = {(e,) for way in sources for e in graph.by_way.get(way, ())
             if via or not junctions or graph.edges[e].target in junctions}
    for way in via:
        extended = {q for p in paths for q in _follow(graph, p, way)}
        # Some malformed relations combine independent movements. A via
        # belonging to branch A must not erase branch B's direct turn.
        # Keep all connected ordered subsequences only for composite bans.
        paths = paths | extended if branches else extended
    complete = set()
    for path in paths:
        first, last = graph.edges[path[0]], graph.edges[path[-1]]
        for eid in graph.outgoing.get(last.target, ()):
            exit_ = graph.edges[eid]
            if exit_.way not in targets:
                continue
            if len(path) == 1 and first.way == exit_.way:
                reverse = first.nodes == exit_.nodes[::-1]
                if reverse != kind.endswith("u_turn"):
                    continue
            complete.add((*path, eid))
    return complete


def _forbid_other_exits(graph: CarGraph, allowed: set[Path]) -> set[Path]:
    next_edges = defaultdict(set)
    for path in allowed:
        for i in range(1, len(path)):
            next_edges[path[:i]].add(path[i])
    return {(*prefix, e) for prefix, permitted in next_edges.items()
            for e in graph.outgoing[graph.edges[prefix[-1]].target] if e not in permitted}


def _guard(graph: CarGraph, sources: set[int], targets: set[int], via: list[int],
           junctions: set[int], only: bool, kind: str) -> set[Path]:
    """Quarantine at the narrowest identifiable approach, not city-wide.

    Relations sometimes still point at an earlier segment of a split way.
    Preserve the surviving via -> to movement even if 'from' no longer meets
    it. Do not invent a connection based on road names or distance.
    """
    incoming = {e for w in sources for e in graph.by_way.get(w, ())}
    outgoing = {e for w in targets for e in graph.by_way.get(w, ())}
    points = set(junctions)
    via_edges = {e for w in via for e in graph.by_way.get(w, ())}
    for e in via_edges:
        points.update((graph.edges[e].source, graph.edges[e].target))
    if not points:
        points = ({graph.edges[e].target for e in incoming} if incoming else
                  {graph.edges[e].source for e in outgoing})

    at_via = {e for n in points for e in graph.incoming.get(n, ())}
    approaches = incoming & at_via
    # Reversed one-way approaches which actually meet the via cannot
    # trigger a turn. A *disconnected* member, however, is not such proof.
    if sources and not approaches and all(
        w in graph.ways and points.intersection(graph.ways[w].nodes) for w in sources
    ):
        return set()
    if not approaches and via_edges and not only:
        ways = {graph.edges[e].way for e in at_via} - {via[0]}
        surviving = _movements(graph, ways, targets, via, junctions, kind)
        if surviving:
            return surviving

    blocked = set()
    for n in points:
        ins = set(graph.incoming.get(n, ()))
        outs = set(graph.outgoing.get(n, ()))
        if approaches:
            ins.intersection_update(approaches)
            # Even with a missing exit, a surviving via still distinguishes
            # the prohibited branch from traffic going straight past it.
            if not only and outs & via_edges:
                outs.intersection_update(via_edges)
        elif not only:
            if via_edges:
                outs.intersection_update(via_edges)
            elif outgoing & outs:
                outs.intersection_update(outgoing)
        blocked.update(product(ins, outs))
    return blocked


def _compile_kind(graph: CarGraph, rel: Relation, kind: str) -> tuple[str, str, set[Path]]:
    if kind not in KINDS:
        raise ValueError(f"unsupported turn {kind!r} in relation {rel.id}")
    sources = {w for t, w, role in rel.members if t == "w" and role == "from"}
    targets = {w for t, w, role in rel.members if t == "w" and role == "to"}
    via = [w for t, w, role in rel.members if t == "w" and role == "via"]
    nodes = {n for t, n, role in rel.members if t == "n" and role == "via"}
    only = kind.startswith("only_")
    composite = (len(nodes) > 1 or len(sources) > 1 and kind != "no_entry"
                 or len(targets) > 1 and kind != "no_exit")
    if not rel.members:
        raise ValueError(f"relation {rel.id} has no identifiable members")

    if sources and not any(graph.by_way.get(w) for w in sources):
        return "unreachable", "approach not in car graph", set()
    if not only and ((targets and not any(graph.by_way.get(w) for w in targets))
                     or not composite and any(not graph.by_way.get(w) for w in via)):
        return "unreachable", "prohibited exit or via not in car graph", set()

    paths = _movements(graph, sources, targets, via, nodes, kind, branches=composite and not only)
    if paths:
        blocked = _forbid_other_exits(graph, paths) if only else paths
        if composite:
            # Match every approach, even when only one branch is complete.
            # Include later via members in the quarantine of incomplete arms.
            matched = {p[0] for p in paths}
            for way in sources:
                entries = set(graph.by_way.get(way, ()))
                if entries and not entries & matched:
                    blocked.update(_guard(graph, {way}, targets, via, nodes, only, kind))
                elif len(nodes) > 1:
                    # An unsplit OSM way may be the incoming road at two
                    # different declared junctions. A match at one is not
                    # evidence of a complete manoeuvre at the other.
                    for eid in entries - matched:
                        node = graph.edges[eid].target
                        if node in nodes:
                            blocked.update((eid, e) for e in graph.outgoing.get(node, ()))
        if not blocked:
            return "unreachable", "only permitted exits exist", set()
        if bool(via) == bool(nodes) or composite:
            return "guarded", "nonstandard members matched by connectivity", blocked
        return "exact", "directed movement", blocked

    # Only classify a missing direction as impossible if the declared members
    # actually meet there in the source; malformed relations take the guard path.
    if len(nodes) == 1 and not via and sources and targets and not only:
        node = next(iter(nodes))
        if all(w in graph.ways and node in graph.ways[w].nodes for w in sources | targets):
            return "unreachable", "direction excludes movement", set()
    if via and not nodes and len(sources) == len(targets) == 1 and not only:
        chain = [*sources, *via, *targets]
        if all(set(graph.ways[a].nodes).intersection(graph.ways[b].nodes)
               for a, b in pairwise(chain)):
            return "unreachable", "direction excludes movement", set()
    blocked = _guard(graph, sources, targets, via, nodes, only, kind)
    if blocked:
        return "guarded", "incomplete or disconnected movement; quarantined", blocked
    if not (sources or targets or via or nodes):
        raise ValueError(f"relation {rel.id} has no identifiable approach")
    return "unreachable", "no car transitions at referenced approach", set()


def compile_policy(graph: CarGraph, inventory: set[int]) -> dict:
    """Inventory must be collected independently, before filtering the extract."""
    if len(graph.relations) != len(inventory) or {r.id for r in graph.relations} != inventory:
        raise ValueError("restriction inventory mismatch or duplicate relation")
    records = []
    for rel in sorted(graph.relations, key=lambda r: r.id):
        if not any((k == "restriction" or k.startswith("restriction:")) and value.strip()
                   for k, value in rel.tags.items()):
            raise ValueError(f"restriction {rel.id} is missing its action")
        turn = car_restriction(rel.tags)
        status, reason = "exempt", "not applicable to a passenger car"
        bans = {}
        for kind in sorted(turn.kinds):
            disposition, note, blocked = _compile_kind(graph, rel, kind)
            if blocked:
                bans[kind] = sorted(blocked)
            if status != "guarded" and (blocked or not bans):
                status, reason = disposition, note
        if bans and turn.conservative:
            status, reason = "guarded", reason + "; conservative schedule"
        records.append({
            "id": rel.id, "tags": rel.tags, "members": rel.members,
            "status": status, "reason": reason, "bans": bans,
        })
    return {
        "version": 1,
        "inventory": sorted(inventory),
        "relations": records,
        "barriers": sorted(pair for node in graph.barriers
                           for pair in product(graph.incoming.get(node, ()), graph.outgoing.get(node, ()))),
        "timed_barriers": [
            (tags, sorted(product(graph.incoming[node], graph.outgoing[node])))
            for node, tags in sorted(graph.timed_barriers.items())
            if node in graph.incoming and node in graph.outgoing
        ],
        "timed": [(eid, tags, forward) for eid, (tags, forward) in graph.timed.items()],
    }
