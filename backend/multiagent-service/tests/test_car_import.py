import csv
import json

import pytest

from src.road_rules.ingest import prepare_files


def test_build_inputs_preserve_ids_direction_geometry_and_inventory(tmp_path):
    rel = """<relation id="8700000000"><tag k="type" v="restriction"/>
      <tag k="restriction" v="no_left_turn"/>
      <member type="way" ref="31" role="from"/><member type="node" ref="2" role="via"/>
      <member type="way" ref="32" role="to"/></relation>"""
    raw = tmp_path / "inventory.osm"
    roads = tmp_path / "roads.osm"
    raw.write_text(f"<osm>{rel}</osm>")
    streets = """
      <node id="10000000000" lat="25" lon="121.1"/>
      <node id="2" lat="25" lon="121.2"/>
      <node id="3" lat="25.1" lon="121.2"/>
      <node id="4" lat="25.01" lon="121.15"/>
      <way id="31"><nd ref="10000000000"/><nd ref="4"/><nd ref="2"/>
        <tag k="highway" v="primary"/><tag k="oneway" v="yes"/>
        <tag k="name" v="Zhongxiao,Sec.4"/></way>
      <way id="32"><nd ref="2"/><nd ref="3"/>
        <tag k="highway" v="residential"/></way>"""
    roads.write_text(f"<osm>{streets}</osm>")
    with pytest.raises(ValueError, match="inventory"):
        prepare_files(roads, raw, tmp_path, "a" * 64, "b" * 64)
    roads.write_text(f"<osm>{streets}{rel}</osm>")
    prepare_files(roads, raw, tmp_path, "a" * 64, "b" * 64)
    with (tmp_path / "edges.csv").open(encoding="utf-8") as f:
        edges = list(csv.reader(f))
    assert len(edges) == 3
    assert "Zhongxiao,Sec.4" in edges[0]
    assert "121.15 25.01" in edges[0][-1]
    assert "10000000000" in (tmp_path / "nodes.csv").read_text()
    with (tmp_path / "policy.csv").open(encoding="utf-8") as f:
        doc = json.loads(next(csv.reader(f))[0])
    assert doc["inventory"] == [8700000000]
    assert doc["publication"]["source_hash"] == "b" * 64
    assert doc["relations"][0]["bans"] == {"no_left_turn": [[1, 2]]}


def test_reject_empty_inventory_even_for_nondefault_region(tmp_path, monkeypatch):
    monkeypatch.setenv("BBOX", "121.450,24.960,121.670,25.210")
    raw = tmp_path / "inventory.osm"
    raw.write_text("<osm/>")
    with pytest.raises(ValueError, match="empty restriction inventory"):
        prepare_files(raw, raw, tmp_path, "a" * 64, "b" * 64)
