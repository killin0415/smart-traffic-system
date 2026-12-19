"""Check candidate camera directions against the same graph the router uses."""

import argparse
import asyncio
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.agents.queue_overlay import match_approaches
from src.agents.routing import RoadGraph
from src.db import async_session, engine


def describe(graph, camera):
    point = camera["intersection"]
    lat, lng, bearing = point["lat"], point["lng"], camera["approach_bearing_deg"]
    if not all(math.isfinite(x) for x in (lat, lng, bearing)) or not (
        -90 <= lat <= 90 and -180 <= lng <= 180 and 0 <= bearing < 360
    ):
        raise ValueError(f"{camera['camera_id']}: invalid coordinates or bearing")
    nid, entries = match_approaches(graph, lat, lng, bearing)
    yield f"{camera['camera_id']}: node={nid} matches={len(entries)}"
    for eid, heading in entries.items():
        edge = graph.edges[eid]
        src, dst = graph.nodes[edge.source_node_id], graph.nodes[edge.target_node_id]
        yield (
            f"  edge={eid} {edge.road_name} bearing={heading:.1f}° "
            f"length={edge.length_km * 1000:.1f}m "
            f"({src.latitude:.6f},{src.longitude:.6f}) -> "
            f"({dst.latitude:.6f},{dst.longitude:.6f})"
        )


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cameras",
        type=Path,
        default=ROOT.parent / "cctv-service/config/cameras.json",
    )
    args = parser.parse_args()
    cameras = json.loads(args.cameras.read_text(encoding="utf-8-sig"))
    if not cameras:
        parser.error("No camera candidates: supply --cameras or calibrate config/cameras.json")
    try:
        async with async_session() as db:
            graph = await RoadGraph.from_db(db)
        for camera in cameras:
            for line in describe(graph, camera):
                print(line)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
