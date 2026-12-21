"""Produce transaction-local COPY inputs; never write to a live graph here."""
from __future__ import annotations

import csv
import json
import re
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

from .compiler import compile_policy
from .manifest import publication
from .osm_graph import build_graph, read_osm
from .policy import CarPolicy


def _inventory(filename: Path) -> set[int]:
    """Independently scan *all* relations from the unfiltered regional extract."""
    result = set()
    for _, element in ET.iterparse(filename):
        if element.tag != "relation":
            continue
        for tag in element.iterfind("tag"):
            key = tag.get("k", "")
            value = tag.get("v", "")
            if key == "restriction" or key.startswith("restriction:") or (
                key == "type" and (value == "restriction" or value.startswith("restriction:"))
            ):
                rid = int(element.attrib["id"])
                if rid in result:
                    raise ValueError(f"duplicate restriction {rid} in inventory")
                result.add(rid)
                break
        element.clear()
    return result


def _write(filename: Path, rows) -> None:
    with filename.open("w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows(rows)


def prepare_files(roads: Path, inventory: Path, target: Path, recipe: str, source_hash: str) -> None:
    source_ids = _inventory(inventory)
    if not source_ids:
        raise ValueError("empty restriction inventory; refusing to publish")
    with roads.open("rb") as f:
        graph = build_graph(read_osm(f))
    doc = compile_policy(graph, source_ids)
    doc["publication"] = publication(recipe, source_hash)
    (target / "count").write_text(str(len(source_ids)), encoding="ascii")
    CarPolicy.published(doc, {eid: (e.source, e.target) for eid, e in graph.edges.items()})
    ids = {n: i for i, n in enumerate(sorted(graph.incoming.keys() | graph.outgoing.keys()), 1)}
    if not ids or not graph.edges:
        raise ValueError("empty car graph")

    def edge_rows():
        for e in graph.edges.values():
            tags = graph.ways[e.way].tags
            speed = re.match(r"\d+", tags.get("maxspeed", ""))
            limit = int(speed[0]) if speed else None
            coords = (graph.points[n] for n in e.nodes)
            line = ",".join(f"{lon} {lat}" for lat, lon in coords)
            yield (e.id, ids[e.source], ids[e.target], e.way, e.forward,
                   tags.get("name"), tags["highway"], limit or None, e.oneway,
                   f"SRID=4326;LINESTRING({line})")

    _write(target / "nodes.csv", ((id_, n, *graph.points[n]) for n, id_ in ids.items()))
    _write(target / "edges.csv", edge_rows())
    _write(target / "signals.csv", sorted(graph.signals))
    _write(target / "policy.csv", [(json.dumps(doc, ensure_ascii=False, separators=(",", ":")),)])
    print(f"OSM car graph: {len(ids)} nodes, {len(graph.edges)} edges, "
          f"{len(source_ids)} restrictions: {dict(Counter(r['status'] for r in doc['relations']))}")
