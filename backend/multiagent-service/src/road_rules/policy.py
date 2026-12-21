"""Validate a published policy once, then freeze it for a planning instant."""
from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from itertools import pairwise

from .compiler import KINDS
from .manifest import publication
from .profile import allows_car, barrier_blocks, car_restriction
from .schedule import TAIPEI


class TurnIndex:
    """Sparse forbidden-sequence automaton with suffix links.

    State zero means no relevant history. A failure link retains a shorter
    overlapping prefix, e.g. a restriction beginning midway along a via way.
    """

    def __init__(self, paths: Iterable[Sequence[int]] = (), closed: Iterable[int] = ()):
        self.closed = frozenset(closed)
        self._next = [{}]
        terminal = set()
        for path in paths:
            state = 0
            for edge in path:
                if edge not in self._next[state]:
                    self._next[state][edge] = len(self._next)
                    self._next.append({})
                state = self._next[state][edge]
            terminal.add(state)
        self._fail = [0] * len(self._next)
        todo = deque(self._next[0].values())
        while todo:
            parent = todo.popleft()
            for edge, child in self._next[parent].items():
                suffix = self._step(self._fail[parent], edge)
                self._fail[child] = suffix
                if suffix in terminal:
                    terminal.add(child)
                todo.append(child)
        self._terminal = terminal

    def _step(self, state: int, edge: int) -> int:
        while state and edge not in self._next[state]:
            state = self._fail[state]
        return self._next[state].get(edge, 0)

    def advance(self, state: int, edge: int) -> int | None:
        if edge in self.closed:
            return None
        state = self._step(state, edge)
        return None if state in self._terminal else state

    def permits(self, edges: Iterable[int]) -> bool:
        state = 0
        for edge in edges:
            state = self.advance(state, edge)
            if state is None:
                return False
        return True


class CarPolicy:
    """The SQL publication checksum also binds this document to the entire graph."""

    @classmethod
    def published(cls, doc: dict | None, endpoints: Mapping[int, tuple[int, int]]) -> CarPolicy:
        """In-memory test graphs may be empty; production publications may not."""
        stamp = doc.get("publication") if isinstance(doc, dict) else None
        if (not isinstance(stamp, dict) or not doc.get("inventory")
                or stamp != publication(stamp.get("recipe"), stamp.get("source_hash"))):
            raise ValueError("missing or incompatible graph, VD, policy, source or region; run data-init")
        return cls(doc, endpoints)

    def __init__(self, doc: dict, endpoints: Mapping[int, tuple[int, int]]):
        if not isinstance(doc, dict) or doc.get("version") != 1:
            raise ValueError("missing or incompatible car policy; run data-init")
        ids = [row["id"] for row in doc["relations"]]
        if ids != doc["inventory"] or len(ids) != len(set(ids)):
            raise ValueError("incomplete restriction inventory")
        self._static = list(doc["barriers"])
        self._scheduled = []
        self._gates = doc.get("timed_barriers", ())
        for _, paths in self._gates:
            for path in paths:
                self._validate(path, endpoints)
        self._timed = doc["timed"]
        for eid, tags, forward in self._timed:
            if eid not in endpoints or not isinstance(forward, bool) or not allows_car(tags, forward):
                raise ValueError(f"invalid timed road {eid}")
        for record in doc["relations"]:
            status, bans = record["status"], record["bans"]
            rule = car_restriction(record["tags"])
            if (status not in ("exact", "guarded", "exempt", "unreachable")
                    or (status in ("exact", "guarded")) != bool(bans)
                    or (status == "exempt") != (not rule.kinds)
                    or not rule.kinds <= KINDS or not set(bans) <= rule.kinds
                    or any(not paths for paths in bans.values())):
                raise ValueError(f"invalid audit record {record['id']}")
            if rule.window or rule.overrides:
                self._scheduled.append((rule, bans))
            else:
                for paths in bans.values():
                    self._static.extend(paths)
        for path in self._static:
            self._validate(path, endpoints)
        for _, bans in self._scheduled:
            for paths in bans.values():
                for path in paths:
                    self._validate(path, endpoints)
        self._cached: tuple[datetime, TurnIndex] | None = None

    @staticmethod
    def _validate(path, endpoints) -> None:
        if (len(path) < 2 or any(e not in endpoints for e in path)
                or any(endpoints[a][1] != endpoints[b][0] for a, b in pairwise(path))):
            raise ValueError(f"missing or disconnected turn edges {path}")

    def at(self, when: datetime | None = None) -> TurnIndex:
        minute = (when or datetime.now(TAIPEI)).astimezone(TAIPEI).replace(second=0, microsecond=0)
        cached = self._cached
        if cached and cached[0] == minute:
            return cached[1]
        paths = self._static.copy()
        for tags, transitions in self._gates:
            if barrier_blocks(tags, minute):
                paths.extend(transitions)
        for rule, bans in self._scheduled:
            for kind in rule.active_kinds(minute):
                paths.extend(bans.get(kind, ()))
        closed = [eid for eid, tags, forward in self._timed if not allows_car(tags, forward, minute)]
        index = TurnIndex(paths, closed)
        self._cached = minute, index
        return index
