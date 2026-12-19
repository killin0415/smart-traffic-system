"""A new set of Deep SORT identities for each segment."""

from dataclasses import dataclass

from src.detector import Box


@dataclass(frozen=True)
class Track:
    id: str
    box: Box
    class_name: str

    @property
    def point(self) -> tuple[float, float]:
        left, _, right, bottom = self.box
        return (left + right) / 2, bottom


class Tracker:
    def __init__(self, fps, *, factory=None):
        if factory is None:
            from deep_sort_realtime.deepsort_tracker import DeepSort

            factory = DeepSort
        self.factory = factory
        self.max_age = max(1, round(2 * fps))
        self.reset()

    def reset(self):
        self.tracker = self.factory(
            embedder="mobilenet",
            n_init=2,
            max_age=self.max_age,
            embedder_gpu=False,
            half=False,
        )

    def update(self, vehicles, frame) -> tuple[Track, ...]:
        # A missed track still has a Kalman prediction. It is not an observed
        # crossing: the last measured position is authoritative for lost IDs.
        return tuple(
            Track(
                str(t.track_id),
                tuple(map(float, t.to_ltrb(orig=True))),
                t.get_det_class(),
            )
            for t in self.tracker.update_tracks(vehicles, frame=frame)
            if t.is_confirmed() and t.time_since_update == 0
        )
