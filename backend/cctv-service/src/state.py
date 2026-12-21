"""Continuity uses media time. Only publication ordering uses the UTC wall clock."""

from datetime import UTC, datetime, timedelta

from src.cycle import Cycle

TICK = timedelta(microseconds=1)


def within_period(gap_s: float, period_s: float) -> bool:
    """Strict lower bound: a missed start must not look like one slow cycle."""
    return 0.75 * period_s < gap_s <= 1.5 * period_s


class QueueState:
    def __init__(self):
        self.last_observed = None  # survives stop/replacement to break clock ties
        self.reset()

    def reset(self):
        self.context = None
        self._clear_history()

    def _clear_history(self):
        self.previous = None
        self.consecutive = 0
        self.cycles = []

    def segment(self, source: str, loop: int, period: float):
        if self.context != (source, loop, period):
            self._clear_history()
            self.context = (source, loop, period)

    def _stamp(self, end):
        observed = end.astimezone(UTC)
        if self.last_observed is not None:
            observed = max(observed, self.last_observed + TICK)
        self.last_observed = observed
        return observed.isoformat()

    def record(self, cycle: Cycle, uncleared: bool) -> dict:
        period = self.context[2]
        delta = None
        if self.previous is not None:
            gap = (cycle.media_start - self.previous).total_seconds()
            if within_period(gap, period):
                delta = gap
            else:
                self._clear_history()
        self.previous = cycle.media_start
        uncleared = bool(uncleared and cycle.queued_at_green_start)
        self.consecutive = self.consecutive + 1 if uncleared else 0
        state = (
            "congested" if self.consecutive >= 2 else "queued" if uncleared else "clear"
        )
        start = cycle.green_start.astimezone(UTC)
        if self.last_observed is not None:
            start = max(start, self.last_observed)
        end = self._stamp(max(start + TICK, cycle.green_end))
        current = {
            "green_start": start.isoformat(),
            "green_end": end,
            "queued_at_green_start": cycle.queued_at_green_start,
            "crossed_during_green": cycle.crossed_during_green,
            "remaining_at_green_end": cycle.remaining_at_green_end,
            "uncleared": uncleared,
        }
        self.cycles = [self.cycles[-1], current] if self.consecutive >= 2 else [current]
        return {
            "state": state,
            "consecutive_uncleared": self.consecutive,
            "cycles": self.cycles,
            "cycle_length_s": delta,
            "observed_at": end,
        }

    def offline(self, now: datetime) -> dict:
        self.reset()
        return {
            "state": "offline",
            "consecutive_uncleared": 0,
            "cycles": [],
            "cycle_length_s": None,
            "observed_at": self._stamp(now),
        }
