"""A synthetic HGV-only turn for SQL tests without passenger-car bans."""
import json

from src.road_rules.compiler import compile_policy
from src.road_rules.manifest import publication
from src.road_rules.osm_graph import MapData, Relation, build_graph


def fixture_policy():
    rule = Relation(7, {"type": "restriction", "restriction:hgv": "no_left_turn"},
                    [("w", 10, "from"), ("n", 2, "via"), ("w", 20, "to")])
    doc = compile_policy(build_graph(MapData(relations=[rule])), {rule.id})
    doc["publication"] = publication("a" * 64, "b" * 64)
    return doc


def fixture_args():
    doc = fixture_policy()
    stamp = doc["publication"]
    return stamp["recipe"], stamp["source_hash"], json.dumps(doc)
