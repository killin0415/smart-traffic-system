"""Traffic rules apply to an ordinary private passenger car in Taipei."""
from datetime import UTC, datetime, timedelta, timezone

import pytest

from src.road_rules.profile import (
    allows_car,
    barrier_blocks,
    car_restriction,
)
from src.road_rules.schedule import schedule_matches


def at(day=1, hour=8, minute=0):
    # 2026-06-01 is Monday.
    return datetime(2026, 6, day, hour, minute, tzinfo=timezone(timedelta(hours=8)))


@pytest.mark.parametrize("tags,forward,reverse", [
    ({"highway": "busway"}, False, False),
    ({"highway": "service", "service": "alley"}, True, True),
    ({"access": "private", "motor_vehicle": "yes"}, True, True),
    ({"access": "yes", "motor_vehicle": "no"}, False, False),
    ({"motor_vehicle": "no", "motorcar": "permissive"}, True, True),
    ({"motorcar": "destination"}, False, False),
    ({"oneway": "-1"}, False, True),
    ({"oneway": "yes", "oneway:motorcar": "no"}, True, True),
    ({"junction": "roundabout"}, True, False),
    ({"highway": "motorway", "oneway": "no"}, True, True),
    ({"oneway": "reversible"}, False, False),
    ({"motorcar:backward": "no"}, True, False),
    ({"motorcar:forward": "no", "access": "yes"}, False, True),
    ({"motor_vehicle:conditional": "no @ Mo-Fr 07:00-09:00"}, False, False),
    ({"oneway:conditional": "yes @ (Mo-Fr 07:00-09:00)"}, True, False),
    ({"oneway": "yes", "oneway:conditional": "no @ PH"}, True, False),
    ({"access:conditional": "no @ unexpected"}, False, False),
    ({"motorcar": "no", "motorcar:conditional": "yes @ unknown"}, False, False),
])
def test_private_car_and_direction_overrides(tags, forward, reverse):
    road = {"highway": "residential", **tags}
    assert allows_car(road, True, at()) is forward
    assert allows_car(road, False, at()) is reverse


@pytest.mark.parametrize("service", ["driveway", "parking_aisle", "emergency_access", "drive-through"])
def test_shortcut_is_not_a_public_road(service):
    assert not allows_car({"highway": "service", "service": service}, True, at())


def test_node_barrier_is_not_a_made_up_intersection():
    assert barrier_blocks({"barrier": "bollard"})
    assert barrier_blocks({"barrier": "gate", "access": "private"})
    assert not barrier_blocks({"barrier": "gate", "motor_vehicle": "yes"})
    assert not barrier_blocks({"highway": "traffic_signals"})


@pytest.mark.parametrize("tags,kind", [
    ({"restriction": "no_left_turn", "except": "bus;psv"}, "no_left_turn"),
    ({"restriction": "no_left_turn", "except": "bus; motorcar"}, None),
    ({"restriction": "no_u_turn", "except": "motor_vehicle"}, None),
    ({"restriction": "no_left_turn", "restriction:motorcar": "only_right_turn"}, "only_right_turn"),
    ({"restriction:hgv": "no_right_turn"}, None),
    ({"type": "restriction:hgv", "restriction": "no_right_turn"}, None),
    ({"type": "restriction:motor_vehicle", "restriction": "no_left_turn"}, "no_left_turn"),
    ({"restriction:motorcar:conditional": "no_left_turn @ (Mo-Fr 07:00-09:00)"}, "no_left_turn"),
])
def test_car_specific_turn_kind(tags, kind):
    assert car_restriction(tags).kinds == ({kind} if kind else set())


def test_time_windows_are_local_inclusive_start_exclusive_end():
    schedule = "Mo-Fr 07:00-09:00, 17:00-19:00"
    assert schedule_matches(schedule, at(hour=7).astimezone(UTC))
    assert not schedule_matches(schedule, at(hour=9))
    assert schedule_matches(schedule, at(hour=18))
    assert not schedule_matches(schedule, at(day=7))
    assert schedule_matches("Fr 22:00-02:00", at(day=6, hour=1))
    assert not schedule_matches("Fr 22:00-02:00", at(day=6, hour=2))
    assert schedule_matches("Mo,Tu,Th,Fr 07:00-09:00; We 06:00-07:00", at())
    assert not schedule_matches("Mo,Tu,Th,Fr 07:00-09:00; We 06:00-07:00", at(day=3))
    assert not schedule_matches("Mo,Tu,Th,Fr 07:00-09:00; We 06:00-07:00", at(hour=12))
    assert schedule_matches("Sa-Su, PH", at()) is None
    assert schedule_matches("Mo-Fr 07:00-09:00, Mo-Fr 17:00-20:00", at(hour=18))
    assert schedule_matches("Mo-Fr 07:00-09:00, Mo-Fr 17:00-20:00", at(hour=12)) is False
    assert schedule_matches("06:00-24:00", at(hour=23, minute=59))
    assert schedule_matches("Mo-Fr 07:00-09:00; PH off", at()) is None
    assert schedule_matches("Mo-Fr 07:00-09:00; PH off", at(hour=10)) is False
    assert schedule_matches("weightrating > 15", at()) is False
    assert schedule_matches("invalid", at()) is None


@pytest.mark.parametrize("tags,at8,at11", [
    ({"restriction:conditional": "no_left_turn@07:00-09:00,17:00-19:00"}, True, False),
    ({"restriction": "no_left_turn", "restriction:conditional": "none @ (Mo-Fr 07:00-09:00)"}, False, True),
    ({"restriction": "no_left_turn", "restriction:conditional": "none @ strange"}, True, True),
    ({"restriction": "no_left_turn", "hour_on": "07:00", "hour_off": "10:00"}, True, False),
    ({"restriction": "no_left_turn", "hours_on": "7-9,17-19"}, True, False),
    ({"restriction": "no_left_turn", "opening_hours": "07:00-09:00"}, True, False),
    ({"restriction:conditional": "no_left_turn @ (Mo-Fr 07:00-09:00; PH off)"}, True, False),
    ({"restriction:conditional": "no_left_turn @ unrecognised"}, True, True),
])
def test_legacy_and_conditional_turns(tags, at8, at11):
    rule = car_restriction(tags)
    assert bool(rule.active_kinds(at())) is at8
    assert bool(rule.active_kinds(at(hour=11))) is at11


@pytest.mark.parametrize("expr,day,hour,result", [
    ("PH 11:00-21:00", 1, 10, False),
    ("PH 11:00-21:00", 1, 11, None),
    ("Mo-Fr 07:00-09:00; PH 17:00-19:00", 1, 8, True),
    ("Mo-Fr 07:00-09:00; PH 17:00-19:00", 1, 12, False),
    ("Mo-Fr 07:00-09:00; PH 17:00-19:00", 1, 18, None),
    ("Sa-Su,PH 11:00-19:00", 7, 12, True),
    ("Sa-Su,PH 11:00-19:00", 1, 12, None),
    ("Sa-Su,PH 11:00-19:00", 1, 8, False),
    ("Mo-Fr 07:00-09:00; PH,Sa-Su off", 7, 8, False),
    ("Mo-Fr 07:00-09:00; PH,Sa-Su off", 1, 8, None),
])
def test_holidays_are_indeterminate_only_when_they_could_change_the_result(expr, day, hour, result):
    assert schedule_matches(expr, at(day, hour)) is result


def test_a_vehicle_specific_conditional_does_not_erase_the_general_rule_outside_its_window():
    rule = car_restriction({"restriction:conditional": "no_left_turn @ (Mo-Fr 07:00-10:00)",
                            "restriction:motorcar:conditional": "none @ (Mo-Fr 08:00-09:00)"})
    assert rule.kinds == {"no_left_turn"}
    assert rule.active_kinds(at(hour=7)) == {"no_left_turn"}
    assert not rule.active_kinds(at(hour=8))
    assert rule.active_kinds(at(hour=9)) == {"no_left_turn"}
    assert not rule.active_kinds(at(hour=10))


@pytest.mark.parametrize("case,allowed", [
    ({"name": "橋下機車專用道"}, False),
    ({"name:en": "Motorcycle only"}, False),
    ({"name": "大橋機慢車專用道"}, False),
    ({"name": "公車專用道"}, False),
    ({"name": "幹道大客車專用道", "highway": "primary"}, False),
    ({"name": "計程車及復康巴士專用道"}, False),
    ({"name": "地下停車場入口"}, False),
    ({"name": "停車場出口匝道", "highway": "trunk_link"}, False),
    ({"name": "社區停車場"}, False),
    ({"name": "停車場路", "highway": "residential"}, True),
    ({"name": "汽車出入口/機車出口"}, False),
    ({"bus": "designated", "emergency": "designated"}, False),
    ({"motorcycle": "designated"}, False),
    ({"motorcycle": "designated", "motorcar": "designated"}, True),
    ({"motorcycle": "designated", "highway": "secondary_link"}, True),
    ({"motorcar:lanes": "no|no"}, False),
    ({"motor_vehicle:lanes:forward": "no|private"}, False),
    ({"motor_vehicle:lanes:backward": "no|private"}, True),
    ({"access:lanes:forward": "||no"}, True),
    ({"motorcar": "yes", "access:lanes": "no|no"}, True),
    ({"access:lanes": "no|no", "motorcar:lanes": "no|yes"}, True),
    ({"name": "左轉專用道"}, True),
    ({"motorcycle": "yes", "name": "汽機車共用道"}, True),
    ({"motorcar": "yes|yes|yes"}, True),
    ({"motorcar": "no|no"}, False),
    ({"motor_vehicle": "|||no"}, False),
])
def test_conservative_special_use_and_lane_shaped_access_values(case, allowed):
    assert allows_car({"highway": "service", **case}, True, at()) is allowed


@pytest.mark.parametrize("barrier", [
    "motorcycle_barrier", "kissing_gate", "wicket_gate", "sliding_gate", "spikes", "yes",
])
def test_unconfirmed_physical_access_is_not_a_public_car_shortcut(barrier):
    assert barrier_blocks({"barrier": barrier})
    assert barrier_blocks({"barrier": "gate", "locked": "yes", "vehicle": "designated"})
    assert not barrier_blocks({"barrier": "toll_booth"})
    assert not barrier_blocks({"barrier": "entrance"})


@pytest.mark.parametrize("fields,expected", [
    ({"motorcar": "yes|yes|no", "lanes": "3"}, True),
    ({"motorcar": "yes|yes|yes|no", "lanes": "3", "cycleway:right": "lane"}, True),
    ({"motorcar": "yes|yes|yes|no", "lanes": "3"}, False),
    ({"motorcar": "yes|yes|no", "lanes": "3", "oneway": "no"}, False),
    ({"motorcar": "yes|unknown|no", "lanes": "3"}, False),
    ({"motor_vehicle": "|||no", "lanes": "4"}, False),
])
def test_explicit_public_lane_with_consistent_oneway_evidence(fields, expected):
    t = {"highway": "secondary", "oneway": "yes", **fields}
    assert allows_car(t, True, at()) is expected
    assert not allows_car(t, False, at())


@pytest.mark.parametrize("name", [
    "洗車道", "洗車道1", "南港加油站", "婆婆橋步道", "私人通道", "貓纜維修路線",
    "計程車排班通道", "排班計程車道", "舞台裝載車道", "健康大樓車道", "兒童醫院車道",
])
def test_destination_only_service_and_foot_paths_cannot_be_through_roads(name):
    assert not allows_car({"highway": "service", "name": name}, True, at())


def test_walking_trail_tag_is_not_an_alley_and_road_names_are_not_substrings():
    assert not allows_car({"highway": "service", "sac_scale": "hiking"}, True, at())
    for name in ("大屯山車道", "工專路", "汽車專用", "右轉專用道", "加油站路", "公園路20巷"):
        assert allows_car({"highway": "service", "name": name}, True, at())


@pytest.mark.parametrize("tag,value", [
    ("width", "1"), ("width", "1.5 m"), ("maxwidth", "1"),
    ("maxwidth:physical", "5'6\""), ("maxheight", "1.5"), ("maxheight:physical", "155 cm"),
    ("maxlength", "4.1 m"), ("maxweight", "1.5"), ("maxweight", "1500 kg"),
    ("maxheight", "below_default"),
])
def test_explicit_clearance_and_size_limits_on_roads_and_barriers(tag, value):
    assert not allows_car({"highway": "residential", tag: value}, True, at())
    assert barrier_blocks({"barrier": "gate", "motorcar": "yes", tag: value}, at())


def test_directional_clearance_keeps_legal_direction_and_ignores_other_modes():
    tags = {"highway": "secondary", "maxwidth:backward": "1.5", "maxheight": "15'0\"",
            "maxweight:hgv": "1", "width": "2", "maxlength": "4.5", "maxweight": "2 t"}
    assert allows_car(tags, True, at())
    assert not allows_car(tags, False, at())
    assert not barrier_blocks({"highway": "crossing", "width": "1"})  # width of a crossing
    assert not barrier_blocks({"barrier": "height_restrictor", "maxheight": "2.1 m"})
    assert allows_car({"highway": "primary", "maxheight": "default"}, True, at())
