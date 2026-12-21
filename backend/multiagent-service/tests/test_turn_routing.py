import random
from unittest.mock import MagicMock

import pytest

from src.agents import routing
from src.agents.queue_overlay import EdgeDelay, QueueSnapshot
from src.agents.routing import astar, find_top_k_routes
from src.road_rules.policy import TurnIndex
from tests.queue_samples import network


def approach_graph():
    # Edge 1 reaches 2 first, but only the longer arrival via 4 can use 2->3.
    g = network({n: (25.0, 121.5 + n / 10000, n == 2) for n in range(1, 7)},
                {1: (1, 2, 5), 2: (2, 3, 5), 3: (1, 4, 12), 4: (4, 2, 8),
                 5: (2, 5, 23), 6: (5, 3, 24), 7: (2, 6, 30), 8: (6, 3, 30)})
    g.turns = TurnIndex([(1, 2), (3, 4, 5)])
    return g


def test_legal_more_expensive_arrival_survives_and_top_k_does_not_reopen_a_turn():
    g = approach_graph()
    best = astar(g, 1, 3)
    assert best[:2] == ([1, 4, 2, 3], [3, 4, 2])
    assert best[2] * 3600 == pytest.approx(45)
    routes = find_top_k_routes(g, 1, 3, k=5)
    assert len(routes) >= 2
    assert all(g.turns.permits(edges) for _, edges, _ in routes)
    assert [r[2] for r in routes] == sorted(r[2] for r in routes)
    assert astar(g, 1, 3, {1: 0.000001, 2: 0.000001})[1] == [3, 4, 2]
    assert astar(g, 2, 3)[1] == [2]


def test_neither_wider_search_nor_queue_baseline_may_ignore_a_ban_or_closed_edge():
    g = approach_graph()
    g.turns = TurnIndex([(1, 2), (4, 2)], closed=[5, 8])
    assert astar(g, 1, 3) is None
    assert find_top_k_routes(g, 1, 3, search_box=routing.SearchBox(20, 30, 110, 130)) == []
    delays = QueueSnapshot({1: EdgeDelay(0.1, 1.0, (), None)}, {})
    assert routing._compare_without_queue(g, delays, 1, 3, None, 0.1) is None


def test_real_revisit_has_two_queue_waits_and_two_internal_signals():
    g = network({n: (25, 121.5 + n / 10000, n == 2) for n in range(5)},
                {1: (0, 1, 5), 2: (1, 2, 35), 3: (2, 3, 5), 4: (2, 4, 5), 5: (4, 1, 5)})
    g.turns = TurnIndex([(1, 2, 3)])
    nodes, edges, cost = astar(g, 0, 3)
    assert nodes == [0, 1, 2, 4, 1, 2, 3]
    assert cost * 3600 == pytest.approx(130)
    delays = QueueSnapshot({2: EdgeDelay(5 / 3600, 30 / 3600, (), None)}, {})
    assert delays.delay_hours(edges) * 3600 == pytest.approx(60)


def test_request_freezes_one_schedule_for_alternatives():
    g = approach_graph()
    g.policy = MagicMock()
    g.policy.at.side_effect = [g.turns, TurnIndex()]
    g.turns = None
    routes = find_top_k_routes(g, 1, 3, k=3)
    assert len(routes) > 1
    assert g.policy.at.call_count == 1
    assert all(edges != [1, 2] for _, edges, _ in routes)


def enumerate_paths(links, u=0, route=(), seconds=0):
    if u == 7:
        yield route, seconds
    for e, (a, b, w) in links.items():
        if u == a:
            cost = seconds + w + (20 if b % 3 == 1 and b != 7 else 0)
            yield from enumerate_paths(links, b, route + (e,), cost)


def test_state_space_agrees_with_independent_exhaustive_paths_on_small_dags():
    rng = random.Random(725)
    for _ in range(60):
        arcs = [(i, j) for i in range(7) for j in range(i + 1, 8)
                if j == i + 1 or rng.random() < 0.4]
        links = {eid: (a, b, rng.randint(1, 100)) for eid, (a, b) in enumerate(arcs, 1)}
        g = network({n: (25.0, 121.5 + n / 1000, n % 3 == 1) for n in range(8)}, links)
        paths = list(enumerate_paths(links))
        banned = {p[i:i + size] for p, _ in paths for size in (2, 3, 4)
                  for i in range(len(p) - size + 1) if rng.random() < 0.04}
        g.turns = TurnIndex(banned)
        costs = [w for p, w in paths if not any(
            p[i:i + len(b)] == b for b in banned for i in range(len(p))
        )]
        result = astar(g, 0, 7)
        if costs:
            assert result[2] * 3600 == pytest.approx(min(costs))
        else:
            assert result is None
