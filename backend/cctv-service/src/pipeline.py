"""Commands are serialized per camera. Only its worker commits and publishes."""

import logging
import threading
from dataclasses import dataclass, field

from src.analysis import Analyzer
from src.config import LABELS, Camera
from src.publisher import Publisher, build_event
from src.snapshot import SnapshotStore, render
from src.sources import LiveSegmentSource, ReplaySource, preflight, utcnow
from src.state import QueueState
from src.taipei_player import SourceError

logger = logging.getLogger(__name__)


class Conflict(ValueError):
    pass


class ModelUnavailable(RuntimeError):
    pass


@dataclass
class _Run:
    source: str
    reader: ReplaySource | LiveSegmentSource
    cancel: threading.Event = field(default_factory=threading.Event)
    ready: threading.Event = field(default_factory=threading.Event)
    reason: str | None = None
    thread: threading.Thread | None = None


class CameraWorker:
    def __init__(
        self,
        camera: Camera,
        classifier,
        *,
        root=None,
        labels_path=LABELS,
        publisher=None,
        analyzer_factory=Analyzer,
    ):
        self.camera = camera
        self.classifier = classifier
        self.root = root
        self.labels_path = labels_path
        self.publisher = publisher or Publisher()
        self.analyzer_factory = analyzer_factory
        self.snapshots = SnapshotStore()
        self.state = QueueState()
        self.commands = threading.Lock()
        # The commit lock never covers inference, network I/O or joins.
        self.commit = threading.Lock()
        self.idle = threading.Event()
        self.idle.set()
        self.current = None
        self._status = self._initial("idle")

    def _initial(self, source, session_id=None):
        return {
            "camera_id": self.camera.camera_id,
            "source": source,
            "session_id": session_id,
            "observed_at": None,
            "last_reason": None,
            "state": "offline",
            "consecutive_uncleared": 0,
        }

    def status(self):
        with self.commit:
            return self._status.copy()

    def _can_start(self):
        if not self.classifier.model_loaded:
            raise ModelUnavailable("queue model not loaded")
        if self.status()["source"] == "live":
            raise Conflict("live segment already starting or running")

    def replay(self, session_ids):
        with self.commands:
            self._can_start()
            clips = preflight(self.camera, session_ids, self.root, self.labels_path)
            return self._start(_Run("replay", ReplaySource(clips)), session_ids[0])

    def live(self, duration_s):
        with self.commands:
            self._can_start()
            if not self.camera.signal_roi:
                raise Conflict("live segment requires signal_roi")
            return self._start(
                _Run("live", LiveSegmentSource(self.camera.ccd_id, duration_s))
            )

    def _start(self, run, session_id=None):
        self._stop()
        run.thread = threading.Thread(
            target=self._work,
            args=(run,),
            name=f"cctv-{self.camera.camera_id}",
            daemon=True,
        )
        with self.commit:
            self._status = self._initial(run.source, session_id)
            accepted = self._status.copy()
            self.current = run
            self.idle.clear()
        run.thread.start()
        run.ready.wait()
        return accepted

    def _stop(self):
        with self.commit:
            run = self.current
            if run is None:
                return
            run.reason = run.reason or "stopped"
            run.cancel.set()
        run.thread.join()

    def stop(self):
        with self.commands:
            self._stop()
            return self.status()

    def _publish(self, event):
        try:
            self.publisher.publish(event)
        except Exception:
            logger.exception("queue.event failed for %s", self.camera.camera_id)

    def _process(self, run, analysis):
        """Until commit, stop can discard the entire result, including its JPEG."""
        latest = render(self.camera, analysis.sample, analysis.original)
        if not analysis.completed:
            with self.commit:
                if not run.cancel.is_set():
                    self.snapshots.update(latest)
            return
        for cycle, sample in analysis.completed:
            if run.cancel.is_set():
                return
            uncleared = self.classifier.predict(cycle)
            still = render(self.camera, sample, cycle.original)
            with self.commit:
                if run.cancel.is_set():
                    return
                stats = self.state.record(cycle, uncleared)
                event = build_event(self.camera, run.source, stats)
                self.snapshots.update(latest, (event["observed_at"], still))
                self._status.update(
                    {
                        k: stats[k]
                        for k in ("state", "observed_at", "consecutive_uncleared")
                    }
                )
            self._publish(event)

    def _work(self, run):
        run.ready.set()
        reason = "stream_open_failed"
        iterator = None
        try:
            analyzer = self.analyzer_factory(self.camera)
            iterator = run.reader.frames(run.cancel)
            for frame in iterator:
                if run.cancel.is_set():
                    break
                if frame.first:
                    period = (
                        frame.clip.cycle_length_s
                        if frame.clip
                        else self.camera.cycle_length_s
                    )
                    self.state.segment(run.source, frame.loop, period)
                    with self.commit:
                        self._status["session_id"] = (
                            frame.clip.session_id if frame.clip else None
                        )
                analysis = analyzer.process(frame)
                if run.cancel.is_set():
                    break
                if analysis is not None:
                    self._process(run, analysis)
                if run.cancel.is_set():
                    break
            if run.source == "live":
                reason = "segment_ended"
        except SourceError as exc:
            reason = exc.reason
            if reason != "stopped":
                logger.warning("%s: %s", self.camera.camera_id, exc)
        except Exception:
            logger.exception("%s: analysis failed", self.camera.camera_id)
        finally:
            with self.commit:
                run.reason = run.reason or reason
            if iterator is not None:
                try:
                    iterator.close()
                except Exception:
                    logger.exception("closing source for %s", self.camera.camera_id)
            self.snapshots.clear()
            stats = self.state.offline(utcnow())
            self._publish(build_event(self.camera, run.source, stats, run.reason))
            with self.commit:
                self._status = self._initial("idle")
                self._status.update(
                    last_reason=run.reason, observed_at=stats["observed_at"]
                )
                self.current = None
                self.idle.set()
