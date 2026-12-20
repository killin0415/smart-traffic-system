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
