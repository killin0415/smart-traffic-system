import pytest

from src.road_rules.compiler import compile_policy
from src.road_rules.osm_graph import MapData, Relation, Way, build_graph


def network(relations, ways=None):
    data = MapData()
    # 1 -> 2 -> 3 -> 4 -> 5. Side exits 2->6 and 3->7.
    ways = ways or {10: [1, 2], 20: [2, 3], 30: [3, 4], 40: [4, 5],
                    50: [2, 6], 60: [3, 7], 70: [8, 2]}
    for wid, refs in ways.items():
        data.points.update({n: (25.0, 121 + n / 1000) for n in refs})
        data.ways[wid] = Way(tuple(refs), {"highway": "residential", "oneway": "yes"})
    data.relations = relations
    return build_graph(data)


def rel(kind="no_left_turn", members=None, rid=88, **tags):
    members = members or [("w", 10, "from"), ("n", 2, "via"), ("w", 20, "to")]
    return Relation(rid, {"restriction": kind, **tags}, members)


def audit(g):
    return compile_policy(g, {r.id for r in g.relations})["relations"]


def bans(g, kind="no_left_turn"):
    return {tuple(p) for p in audit(g)[0]["bans"][kind]}


def test_only_given_approach_is_blocked_not_the_whole_exit_or_junction():
    g = network([rel()])
    assert bans(g) == {(1, 2)}
    assert audit(g)[0]["status"] == "exact"
    assert audit(g)[0]["id"] == 88


@pytest.mark.parametrize("kind", ["no_left_turn", "no_right_turn", "no_straight_on", "no_u_turn"])
def test_via_ways_include_each_split_arc_without_forbidding_other_exits(kind):
    g = network([rel(kind, [("w", 10, "from"), ("w", 20, "via"),
                            ("w", 30, "via"), ("w", 40, "to")])],
                {10: [1, 2], 20: [2, 8, 3], 30: [3, 4], 40: [4, 5], 50: [8, 6]})
    assert bans(g, kind) == {(1, 2, 3, 4, 5)}


def test_only_via_prevents_early_exit_but_allows_the_designated_route():
    g = network([rel("only_straight_on", [("w", 10, "from"), ("w", 20, "via"),
                                         ("w", 30, "via"), ("w", 40, "to")])])
    assert bans(g, "only_straight_on") == {(1, 5), (1, 2, 6)}


def test_multiple_entry_exit_and_same_way_u_turn():
    g = network([rel("no_entry", [("w", 10, "from"), ("w", 70, "from"), ("n", 2, "via"),
                                 ("w", 20, "to")])])
    assert bans(g, "no_entry") == {(1, 2), (7, 2)}
    g = network([rel("no_exit", [("w", 10, "from"), ("n", 2, "via"),
                                ("w", 20, "to"), ("w", 50, "to")])])
    assert bans(g, "no_exit") == {(1, 2), (1, 5)}
    rule = rel("no_u_turn", [("w", 10, "from"), ("n", 2, "via"), ("w", 10, "to")])
    data = MapData(points={n: (25.0, 121.0 + n / 1000) for n in (1, 2, 3)},
                   ways={10: Way((1, 2, 3), {"highway": "secondary"})}, relations=[rule])
    assert bans(build_graph(data), "no_u_turn") == {(1, 2), (4, 3)}


def test_missing_members_are_audited_and_never_open_a_possible_prohibited_turn():
    missing_to = [("w", 10, "from"), ("n", 2, "via")]
    g = network([rel(members=missing_to)])
    assert audit(g)[0]["status"] == "guarded"
    assert bans(g) == {(1, 2), (1, 5)}
    g = network([rel("only_left_turn")], {10: [1, 2], 50: [2, 6]})
    assert bans(g, "only_left_turn") == {(1, 2)}
    g = network([rel()], {10: [1, 2], 50: [2, 6]})
    assert audit(g)[0]["status"] == "unreachable"


def test_no_silent_drop_or_duplicate_and_no_car_exemption_for_a_bus():
    g = network([rel(**{"except": "bus"}), rel(rid=90, **{"except": "motorcar"})])
    assert [r["status"] for r in audit(g)] == ["exact", "exempt"]
    with pytest.raises(ValueError, match="inventory"):
        compile_policy(g, {88, 90, 91})
    g.relations.append(rel())
    with pytest.raises(ValueError, match="inventory"):
        audit(g)


def test_unrecognised_action_cannot_pass_as_car_exemption():
    with pytest.raises(ValueError, match="88"):
        audit(network([rel("new_turn_type")]))


def test_barrier_and_time_limited_roads_also_make_it_into_policy():
    g = network([])
    g.barriers.add(2)
    g.timed[2] = ({"highway": "primary", "access:conditional": "no @ Mo-Fr"}, True)
    doc = compile_policy(g, set())
    assert set(map(tuple, doc["barriers"])) == {(1, 2), (1, 5), (7, 2), (7, 5)}
    assert doc["timed"][0][0] == 2


def test_disconnected_split_approach_cannot_silently_drop_a_turn():
    # The author split way 10 at node 9 and failed to update the relation.
    # There is still a car movement at via=2. The incoming ID is stale, so
    # quarantine movements into the named exit, never an unrelated exit.
    g = network([rel()], {10: [1, 9], 11: [9, 2], 20: [2, 3], 50: [2, 6]})
    assert audit(g)[0]["status"] == "guarded"
    assert bans(g) == {(2, 3)}
    g = network([rel(members=[("w", 10, "from"), ("w", 20, "via"), ("w", 30, "to")])],
                {10: [1, 9], 11: [9, 2], 20: [2, 3], 30: [3, 4], 50: [2, 6]})
    assert audit(g)[0]["status"] == "guarded"
    assert (2, 3, 4) in bans(g)


def test_only_cannot_escape_if_the_via_way_itself_is_not_drivable_in_this_direction():
    g = network([rel("only_straight_on", [("w", 10, "from"), ("w", 20, "via"),
                                         ("w", 30, "to")])],
                {10: [1, 2], 20: [3, 2], 30: [3, 4], 50: [2, 6]})
    assert (1, 4) in bans(g, "only_straight_on")


def test_a_declared_restriction_without_a_vehicle_or_action_cannot_count_as_exempt():
    with pytest.raises(ValueError, match="88"):
        audit(network([Relation(88, {"type": "restriction"}, [("n", 2, "via")])]))


def test_holiday_or_unsupported_schedule_is_visible_even_when_topology_is_exact():
    g = network([rel(**{"restriction:conditional": "none @ PH"})])
    assert audit(g)[0]["status"] == "guarded"
    assert "schedule" in audit(g)[0]["reason"]


def test_reverse_only_via_does_not_quarantine_legal_straight_traffic_for_a_no_turn():
    g = network([rel(members=[("w", 10, "from"), ("w", 20, "via"), ("w", 30, "to")])],
                {10: [1, 2], 20: [3, 2], 30: [3, 4], 50: [2, 6]})
    assert audit(g)[0]["status"] == "unreachable"
    assert not audit(g)[0]["bans"]


def test_a_relation_with_a_via_branch_and_a_separate_direct_branch_protects_both():
    # Shape of real relation 13549963: the first via applies only to one pair.
    g = network([rel(members=[("w", 10, "from"), ("w", 20, "via"), ("w", 30, "to"),
                              ("w", 50, "to"), ("w", 40, "from")])],
                {10: [1, 2], 20: [2, 3], 30: [3, 4], 40: [5, 6], 50: [6, 7], 60: [6, 8]})
    assert audit(g)[0]["status"] == "guarded"
    assert bans(g) == {(1, 2, 3), (4, 5)}


def test_second_incomplete_branch_cannot_hide_behind_an_already_matched_via():
    # An additional 'from' and 'via' without a 'to', as in 7512765.
    g = network([rel(members=[("w", 10, "from"), ("w", 20, "via"), ("w", 30, "to"),
                              ("w", 40, "from"), ("w", 50, "via"), ("n", 7, "via")])],
                {10: [1, 2], 20: [2, 3], 30: [3, 4], 40: [5, 6], 50: [6, 7], 60: [6, 8]})
    assert audit(g)[0]["status"] == "guarded"
    assert (1, 2, 3) in bans(g) and (4, 5) in bans(g)
    assert (4, 6) not in bans(g)  # unrelated exit doesn't enter the known via


@pytest.mark.parametrize("expression", [
    " @ Mo-Fr 07:00-09:00", "no_left_turn", "no_left_turn @ ", "no_left_turn @ ()",
    "no_left_turn @ Mo 08:00-09:00; @ Tu 08:00-09:00",
])
def test_malformed_applicable_conditional_must_not_be_exempt_or_silently_always_on(expression):
    r = rel()
    r.tags.clear()
    r.tags.update({"type": "restriction", "restriction:conditional": expression})
    with pytest.raises(ValueError, match="conditional"):
        audit(network([r]))


def test_one_way_identifier_can_have_two_separate_approaches_even_if_one_is_incomplete():
    g = network([rel(members=[("w", 10, "from"), ("n", 2, "via"), ("w", 20, "to"),
                              ("w", 10, "from"), ("n", 3, "via")])],
                {10: [1, 2, 3], 20: [2, 4], 30: [3, 5], 40: [3, 6]})
    assert bans(g) == {(1, 3), (2, 4), (2, 5)}


def test_blank_specific_action_cannot_erase_a_general_ban():
    with pytest.raises(ValueError, match="restriction:motorcar"):
        audit(network([rel(**{"restriction:motorcar": " "})]))


@pytest.mark.parametrize("expr", ["(Mo-Fr 07:00-09:00", "Mo-Fr 07:00-09:00)", "(Mo-Fr)(07:00-09:00)"])
def test_malformed_exception_cannot_cancel_valid_prohibition(expr):
    from src.road_rules.profile import car_restriction
    from tests.test_car_profile import at

    rule = car_restriction({"restriction": "no_left_turn", "restriction:conditional": "none @ " + expr})
    assert rule.conservative and rule.active_kinds(at(hour=8)) == {"no_left_turn"}
