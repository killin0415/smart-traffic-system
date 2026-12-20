from io import BytesIO

from src.road_rules.osm_graph import build_graph, read_osm


def graph_from_xml(primitives):
    return build_graph(read_osm(BytesIO(("<osm>" + primitives + "</osm>").encode())))


def test_distinct_osm_id_at_same_location_never_connects_overpass():
    g = graph_from_xml("""
      <node id="11" lat="25" lon="121.1"/>
      <node id="12" lat="25" lon="121.2"/>
      <node id="13" lat="25" lon="121.3"/>
      <node id="21" lat="25" lon="121.2"/>
      <node id="22" lat="24" lon="121.2"/>
      <way id="50"><nd ref="11"/><nd ref="12"/><nd ref="13"/>
        <tag k="highway" v="primary"/></way>
      <way id="60"><nd ref="21"/><nd ref="22"/>
        <tag k="highway" v="secondary"/><tag k="oneway" v="-1"/></way>""")
    assert {e.nodes for e in g.edges.values()} == {(11, 12, 13), (13, 12, 11), (22, 21)}
    assert 12 not in g.outgoing
    assert not g.outgoing.get(21)
    assert g.points[12] == g.points[21]


def test_forced_cut_for_via_and_barrier_preserves_real_signal_and_road_shape():
    g = graph_from_xml("""
      <node id="1" lat="25" lon="121.1"/>
      <node id="2" lat="25" lon="121.2"/>
      <node id="3" lat="25" lon="121.3"><tag k="barrier" v="block"/></node>
      <node id="4" lat="25" lon="121.4"><tag k="highway" v="traffic_signals"/></node>
      <way id="41"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="4"/>
        <tag k="highway" v="residential"/></way>
      <way id="42"><nd ref="1"/><nd ref="4"/>
        <tag k="highway" v="service"/><tag k="service" v="driveway"/></way>
      <relation id="51"><member type="way" ref="41" role="from"/>
        <member type="node" ref="2" role="via"/><member type="way" ref="41" role="to"/>
        <tag k="type" v="restriction"/><tag k="restriction" v="no_u_turn"/></relation>""")
    assert set(g.by_way) == {41}
    assert g.signals == {(25.0, 121.4)}
    assert len(g.edges) == 6
    assert set(g.outgoing) == {1, 2, 3, 4}
    assert g.barriers == {3}
    assert g.relations[0].members == [("w", 41, "from"), ("n", 2, "via"), ("w", 41, "to")]


def test_closed_roundabout_remains_routable_and_has_no_self_loop():
    g = graph_from_xml("""
      <node id="1" lat="25" lon="121.1"/>
      <node id="2" lat="25" lon="121.2"/>
      <node id="3" lat="25.1" lon="121.2"/>
      <way id="7"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="1"/>
        <tag k="highway" v="primary"/><tag k="junction" v="roundabout"/></way>""")
    assert len(g.edges) >= 2
    assert all(e.source != e.target and e.forward for e in g.edges.values())
    assert sum(len(e.nodes) - 1 for e in g.edges.values()) == 3


def test_conditional_reverse_is_retained_for_instantaneous_filtering():
    g = graph_from_xml("""
      <node id="1" lat="25" lon="121.1"/>
      <node id="2" lat="25" lon="121.2"/>
      <way id="7"><nd ref="1"/><nd ref="2"/><tag k="highway" v="secondary"/>
        <tag k="oneway" v="yes"/><tag k="oneway:conditional" v="no @ Mo-Fr 07:00-08:00"/></way>""")
    assert len(g.edges) == 2
    assert set(g.timed) == set(g.edges)


def test_node_access_hours_and_non_car_conditions_are_not_permanent_bans():
    from src.road_rules.compiler import compile_policy
    from src.road_rules.policy import CarPolicy
    from tests.test_car_profile import at

    g = graph_from_xml("""
      <node id="1" lat="25" lon="121.1"/>
      <node id="2" lat="25" lon="121.2">
        <tag k="motor_vehicle:conditional" v="no @ 07:00-09:00"/></node>
      <node id="3" lat="25" lon="121.3"/>
      <way id="7"><nd ref="1"/><nd ref="2"/><nd ref="3"/>
        <tag k="highway" v="secondary"/><tag k="oneway" v="yes"/>
        <tag k="hgv:conditional" v="no @ 11:00-13:00"/></way>""")
    doc = compile_policy(g, set())
    assert len(g.edges) == 2
    policy = CarPolicy(doc, {e.id: (e.source, e.target) for e in g.edges.values()})
    assert not policy.at(at()).permits([1, 2])
    assert policy.at(at(hour=11)).permits([1, 2])
    assert doc["timed"] == []


def test_isolated_signal_is_not_lost_inside_a_long_way_or_duplicated_next_to_a_junction():
    g = graph_from_xml("""
      <node id="1" lat="25" lon="121.498"/>
      <node id="2" lat="25" lon="121.499"><tag k="highway" v="traffic_signals"/></node>
      <node id="3" lat="25" lon="121.49995"><tag k="highway" v="traffic_signals"/></node>
      <node id="4" lat="25" lon="121.5"/>
      <way id="7"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="4"/>
        <tag k="highway" v="secondary"/><tag k="oneway" v="yes"/></way>""")
    assert [e.nodes for e in g.edges.values()] == [(1, 2), (2, 3, 4)]
