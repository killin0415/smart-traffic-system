from copy import deepcopy

import pytest

from src.road_rules.compiler import compile_policy
from src.road_rules.policy import CarPolicy, TurnIndex
from tests.test_car_profile import at
from tests.test_turn_compiler import network, rel


def setup():
    g = network([rel(), rel("no_right_turn", [("w", 70, "from"), ("n", 2, "via"),
                                              ("w", 50, "to")], rid=92, hour_on="07:00", hour_off="09:00")])
    g.timed[4] = ({"highway": "primary", "motorcar:conditional": "no @ Mo-Fr 07:00-09:00"}, True)
    return compile_policy(g, {88, 92}), {e.id: (e.source, e.target) for e in g.edges.values()}


@pytest.mark.parametrize("damage", [
    lambda p: p.update(version=0),
    lambda p: p["relations"].pop(),
    lambda p: p["relations"][0].update(bans={}),
    lambda p: p["relations"][0].update(status="not_checked"),
    lambda p: p["relations"][0].update(bans={"no_left_turn": [[1, 999]]}),
    lambda p: p["relations"][0].update(bans={"no_left_turn": [[1, 4]]}),
    lambda p: p["relations"][1].update(id=88),
    lambda p: p["timed"][0].__setitem__(0, 9000),
    lambda p: p.update(barriers=[[3, 2]]),
])
def test_car_policy_rejects_stale_or_missing_movements(damage):
    import json
    doc, edges = setup()
    doc = json.loads(json.dumps(doc))
    damage(doc)
    with pytest.raises(ValueError):
        CarPolicy(doc, edges)


def test_calendar_filters_edge_and_turn_at_request_time_not_import_or_startup():
    doc, edges = setup()
    policy = CarPolicy(deepcopy(doc), edges)
    morning = policy.at(at())
    day = policy.at(at(hour=11))
    assert morning.closed == {4}
    assert day.closed == set()
    assert not morning.permits([1, 2])
    assert not morning.permits([7, 5])
    assert day.permits([7, 5])
    assert not day.permits([1, 2])
    assert not morning.permits([7, 5])  # first view remains frozen


def test_prefix_index_tracks_long_and_short_overlaps_without_rejecting_subpaths():
    turns = TurnIndex([(2, 3, 4, 5), (3, 4, 6), (4, 7), (2, 2, 9)])
    for tail in (5, 6, 7):
        assert not turns.permits([1, 2, 3, 4, tail])
    assert turns.permits([3, 4, 5])
    assert turns.permits([2, 3, 4, 8])
    assert not turns.permits([2, 2, 2, 9])


@pytest.mark.asyncio
async def test_database_loader_never_serves_a_legacy_graph_without_verified_rules():
    from unittest.mock import AsyncMock, MagicMock

    from src.agents.routing import RoadGraph
    from src.db.models import TrafficEdge, TrafficNode

    nodes, edges, invalid = MagicMock(), MagicMock(), MagicMock()
    nodes.scalars.return_value.all.return_value = [
        TrafficNode(id=n, latitude=25, longitude=121 + n / 1000) for n in (1, 2)
    ]
    edges.all.return_value = [
        TrafficEdge(id=7, source_node_id=1, target_node_id=2, length_km=0.1, road_class="primary")
    ]
    edges.all.return_value[0].osm_way_id = edges.all.return_value[0].geojson = None
    invalid.scalar_one_or_none.return_value = None
    session = MagicMock(execute=AsyncMock(side_effect=[nodes, edges, invalid]))
    with pytest.raises(ValueError, match="data-init"):
        await RoadGraph.from_db(session)


@pytest.mark.parametrize("bad", ["empty", "compiler", "bbox", "source_key", "source_hash", "recipe", "legacy"])
def test_startup_rejects_nonmatching_publications(bad):
    from src.road_rules.manifest import publication

    doc, edges = setup()
    doc["publication"] = publication("a" * 64, "b" * 64)
    CarPolicy.published(doc, edges)
    if bad == "legacy":
        del doc["publication"]
    elif bad == "empty":
        doc.update(inventory=[], relations=[])
    else:
        doc["publication"][bad] = "0" * 64 if bad in {"compiler", "source_key"} else "different"
    with pytest.raises(ValueError, match="data-init"):
        CarPolicy.published(doc, edges)


def test_source_url_is_not_persisted_in_inventory_and_must_match_configuration(monkeypatch):
    from src.road_rules.manifest import publication

    monkeypatch.setenv("PBF_URL", "https://example.invalid/private-taipei-pbf")
    doc, edges = setup()
    doc["publication"] = publication("a" * 64, "b" * 64)
    assert "private-taipei" not in str(doc)
    CarPolicy.published(doc, edges)
    monkeypatch.delenv("PBF_URL")
    with pytest.raises(ValueError, match="data-init"):
        CarPolicy.published(doc, edges)


@pytest.mark.asyncio
async def test_invalid_publication_fails_before_any_lifespan_seeding(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    import main

    async def sessions():
        yield MagicMock(execute=AsyncMock(return_value=MagicMock()))

    monkeypatch.setattr(main, "get_session", sessions)
    monkeypatch.setattr(main, "async_session", MagicMock())
    monkeypatch.setattr(main.RoadGraph, "from_db", AsyncMock(side_effect=ValueError("run data-init")))
    for name in ("seed_speed_cameras", "seed_parking_lots"):
        monkeypatch.setattr(main, name, AsyncMock())
    with pytest.raises(ValueError, match="data-init"):
        async with main.lifespan(main.app):
            pytest.fail("invalid graph accepted")
    main.seed_speed_cameras.assert_not_awaited()
    main.seed_parking_lots.assert_not_awaited()


@pytest.mark.asyncio
async def test_database_without_any_routable_edges_is_not_a_successful_startup():
    from unittest.mock import AsyncMock, MagicMock

    from src.agents.routing import RoadGraph

    empty = MagicMock()
    empty.scalars.return_value.all.return_value = []
    empty.all.return_value = []
    with pytest.raises(ValueError, match="data-init"):
        await RoadGraph.from_db(MagicMock(execute=AsyncMock(return_value=empty)))
