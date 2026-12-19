"""Tiny, deterministic networks and wire payloads for queue integration tests."""

from datetime import UTC, datetime, timedelta

from src.agents.routing import GraphEdge, GraphNode, RoadGraph

NOW = datetime(2026, 5, 1, 8, tzinfo=UTC)


def network(nodes, links):
    graph = RoadGraph()
    for nid, point in nodes.items():
        graph.nodes[nid] = GraphNode(nid, *point)
        graph.adjacency[nid], graph.reverse_adjacency[nid] = [], []
    for eid, (u, v, seconds) in links.items():
        graph.edges[eid] = GraphEdge(
            eid,
            u,
            v,
            f"Road {eid}",
            0.1,
            source_lat_lng=nodes[u][:2],
            target_lat_lng=nodes[v][:2],
        )
        graph.adjacency[u].append((v, eid, seconds / 3600))
        graph.reverse_adjacency[v].append((u, eid, seconds / 3600))
    graph.recompute_speed_bound()
    return graph


def event(camera="A", state="congested", seconds=120, at=NOW, *, queued=3, remaining=None, **changes):
    n = {"congested": 2, "queued": 1, "clear": 0, "offline": 0}[state]
    if remaining is None:
        remaining = min(queued, 2) if n else 0
    cycles = []
    if state != "offline":
        for i in reversed(range(max(1, n))):
            end = at - timedelta(seconds=i * 120)
            cycles.append(
                {
                    "green_start": (end - timedelta(seconds=30)).isoformat(),
                    "green_end": end.isoformat(),
                    "queued_at_green_start": queued,
                    "crossed_during_green": queued - remaining,
                    "remaining_at_green_end": remaining,
                    "uncleared": bool(n),
                }
            )
    return {
        "camera_id": camera,
        "name": f"路口 {camera}",
        "source": "replay",
        "latitude": 25.0,
        "longitude": 121.5,
        "approach_bearing_deg": 90,
        "observed_at": at.isoformat(),
        "cycle_length_s": seconds if cycles else None,
        "consecutive_uncleared": n,
        "cycles": cycles,
        "state": state,
        "reason": None if cycles else "stopped",
        "snapshot_url": f"/cctv/cameras/{camera}/snapshot.jpg" if cycles else None,
        **changes,
    }
