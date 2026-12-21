"""Consumer reliability regressions from the 188a139 review (#08, #11, #12).

  - a bad record (tombstone, non-UTF-8 key, non-object JSON) is skipped and
    the next good record is still handled
  - requests older than REQUEST_TTL_SECONDS are dropped (cold start reads
    from `earliest`, so old backlog must not be answered)
  - a slow chat turn does not delay a geocode request
  - a timed-out async step is cancelled (no side effects after the deadline)
  - chat turns of one session never overlap
  - readiness reflects partition assignment; the poll thread is restarted
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import json
import threading
import time
from unittest.mock import MagicMock, patch

import pytest

import src.kafka.consumer as consumer_mod
from src.agents.queue_event import QueueEvent
from src.agents.queue_overlay import QueueAwareWeightProvider
from tests.queue_samples import event, network


class _Msg:
    def __init__(self, topic, key, value, ts_ms=None):
        self._topic, self._key, self._value = topic, key, value
        self._ts = (1, ts_ms) if ts_ms is not None else (0, -1)

    def error(self):
        return None

    def topic(self):
        return self._topic

    def key(self):
        return self._key

    def value(self):
        return self._value

    def timestamp(self):
        return self._ts


def _now_ms():
    return int(time.time() * 1000)


def _drive(messages, *, settle=2.0):
    """Run _consumer_loop over `messages`, wait for workers, return consumer."""
    consumer_mod._stop_event.clear()
    queue = list(messages)
    fake = MagicMock()

    def poll(_t):
        if queue:
            return queue.pop(0)
        time.sleep(0.01)
        return None

    fake.poll.side_effect = poll
    with patch("src.kafka.consumer.Consumer", return_value=fake):
        t = threading.Thread(target=consumer_mod._consumer_loop, daemon=True)
        t.start()
        deadline = time.time() + settle
        while queue and time.time() < deadline:
            time.sleep(0.01)
        time.sleep(0.05)
        consumer_mod._stop_event.set()
        t.join(timeout=settle + 5)  # joins worker pools too
    assert not t.is_alive()
    return fake


def _good(key=b"ok"):
    return _Msg("chat.request", key, json.dumps({"x": 1}).encode(), _now_ms())


@pytest.mark.parametrize(
    "bad",
    [
        _Msg("chat.request", b"k", None),                       # tombstone
        _Msg("chat.request", b"\xff\xfe", b'{"x": 1}'),         # non-UTF-8 key
        _Msg("chat.request", b"k", b"[1, 2, 3]"),               # JSON, not an object
        _Msg("chat.request", b"k", b"\xff not json"),           # undecodable bytes
    ],
)
def test_bad_record_is_skipped_and_next_record_handled(monkeypatch, bad):
    monkeypatch.setenv("KAFKA_SUBSCRIBE_TOPICS", "chat.request")
    seen = []
    with patch.dict(consumer_mod.TOPIC_HANDLERS,
                    {"chat.request": lambda k, d: seen.append(k)}):
        fake = _drive([bad, _good()])
    assert seen == ["ok"]
    fake.close.assert_called_once()


def test_stale_request_is_dropped_fresh_one_handled(monkeypatch):
    monkeypatch.setenv("KAFKA_SUBSCRIBE_TOPICS", "chat.request")
    seen = []
    stale = _Msg("chat.request", b"old", b'{"x": 1}', _now_ms() - 10 * 60 * 1000)
    with patch.dict(consumer_mod.TOPIC_HANDLERS,
                    {"chat.request": lambda k, d: seen.append(k)}):
        _drive([stale, _good(b"new")])
    assert seen == ["new"]


@pytest.mark.parametrize(("key", "payload", "fault"), [
    (b"\xff", json.dumps(event(camera="\ufffd")).encode(), "key"),
    (b"A", b"\xff", "payload"),
    (b"A", b"[1, 2]", "payload"),
    (b"A", b"{", "payload"),
], ids=["key-bytes", "value-bytes", "non-object", "truncated-json"])
def test_malformed_queue_record_never_reaches_handler(key, payload, fault, caplog):
    # A lossy decode of the key must not turn invalid bytes into a matching camera ID.
    assert consumer_mod._decode(_Msg("queue.event", key, payload)) is None
    assert any(
        record.levelname == "WARNING" and "queue.event" in record.message
        and fault in record.message and "key=" in record.message
        for record in caplog.records
    )


@pytest.mark.asyncio
async def test_delayed_offline_is_not_a_request_and_executes_on_event_loop(monkeypatch):
    requests = ["chat.request", "route.request", "geocode.request"]
    monkeypatch.setenv("KAFKA_SUBSCRIBE_TOPICS", ",".join([*requests, "queue.event"]))
    loop = asyncio.get_running_loop()
    now = datetime.now(UTC)
    graph = network({1: (25, 121.499), 2: (25, 121.5)}, {10: (1, 2, 36)})
    provider = QueueAwareWeightProvider(MagicMock(), graph)
    provider.handle_event(QueueEvent.model_validate(event(at=now - timedelta(seconds=90))))
    assert graph.get_weight(10) > 0.01
    records = [_Msg(topic, b"x", b"{}", _now_ms() - 45000) for topic in requests]
    body = event(state="offline", at=now - timedelta(seconds=45))
    records.append(_Msg("queue.event", b"A", json.dumps(body).encode(), _now_ms() - 45000))
    on_loop = []
    original = provider.handle_event

    def track(event):
        on_loop.append(asyncio.get_running_loop())
        original(event)

    monkeypatch.setattr(provider, "handle_event", track)
    monkeypatch.setattr(consumer_mod.kafka_runtime, "get_loop", lambda: loop)
    monkeypatch.setattr(consumer_mod.kafka_runtime, "get_weight_provider", lambda: provider)
    with (
        patch.dict(consumer_mod.TOPIC_HANDLERS, {topic: MagicMock() for topic in requests}),
        patch.object(consumer_mod, "_invoke", wraps=consumer_mod._invoke) as invoke,
        patch.object(consumer_mod, "publish_message") as publish,
    ):
        await asyncio.to_thread(_drive, records)
    invoke.assert_called_once_with(consumer_mod.handle_queue_event, "queue.event", "A", body, None)
    assert on_loop == [loop]
    assert graph.get_weight(10) == 0.01
    assert provider.snapshot().cameras["A"].state == "offline"
    publish.assert_not_called()


def test_slow_chat_does_not_block_geocode(monkeypatch):
    monkeypatch.setenv("KAFKA_SUBSCRIBE_TOPICS", "chat.request,geocode.request")
    done: dict[str, float] = {}
    t0 = time.monotonic()

    def slow_chat(_k, _d):
        time.sleep(1.0)
        done["chat"] = time.monotonic() - t0

    def geocode(_k, _d):
        done["geocode"] = time.monotonic() - t0

    msgs = [
        _Msg("chat.request", b"c", b'{"x": 1}', _now_ms()),
        _Msg("geocode.request", b"g", b'{"x": 1}', _now_ms()),
    ]
    with patch.dict(consumer_mod.TOPIC_HANDLERS,
                    {"chat.request": slow_chat, "geocode.request": geocode}):
        _drive(msgs, settle=3.0)
    assert done["geocode"] < 0.5 < done["chat"]


def test_saturated_chat_pool_pauses_only_chat_and_resumes_without_loss(monkeypatch):
    monkeypatch.setenv("KAFKA_SUBSCRIBE_TOPICS", "chat.request,queue.event")
    chat = MagicMock(topic="chat.request", partition=0)
    camera = MagicMock(topic="queue.event", partition=0)
    broker = MagicMock()
    broker.assignment.return_value = [chat, camera]
    paused = set()
    broker.pause.side_effect = lambda parts: paused.update(p.topic for p in parts)
    broker.resume.side_effect = lambda parts: paused.difference_update(p.topic for p in parts)
    size = consumer_mod._POOL_SIZES["chat.request"] * consumer_mod._QUEUE_FACTOR
    records = [_good(str(n).encode()) for n in range(size + 1)]
    records.append(_Msg("queue.event", b"A", b"{}"))
    handled, release, seen = threading.Event(), threading.Event(), []

    def poll(_timeout):
        for index, record in enumerate(records):
            if record.topic() not in paused:
                return records.pop(index)
        time.sleep(0.005)
        return None

    def busy(key, _body):
        release.wait(3)
        seen.append(int(key))

    broker.poll.side_effect = poll
    consumer_mod._stop_event.clear()
    with (
        patch("src.kafka.consumer.Consumer", return_value=broker),
        patch.dict(consumer_mod.TOPIC_HANDLERS, {
            "chat.request": busy,
            "queue.event": lambda *_: handled.set(),
        }),
    ):
        thread = threading.Thread(target=consumer_mod._consumer_loop, daemon=True)
        thread.start()
        try:
            # No chat worker is free, but the event must go through anyway.
            assert handled.wait(1)
            assert paused == {"chat.request"} and not seen
            release.set()
            until = time.monotonic() + 2
            while len(seen) < size + 1 and time.monotonic() < until:
                time.sleep(0.005)
            assert sorted(seen) == list(range(size + 1))
            assert not paused
        finally:
            release.set()
            consumer_mod._stop_event.set()
            thread.join(4)
    assert not thread.is_alive()
    broker.close.assert_called_once()


@pytest.mark.asyncio
async def test_shutdown_does_not_outlive_kafka_workers(monkeypatch):
    started, release, draining = threading.Event(), threading.Event(), threading.Event()
    real_join = threading.Thread.join

    def accelerated_join(thread, timeout=None):
        # Simulate a handler outlasting a timed join without sleeping ten seconds.
        if thread.name == "kafka-consumer":
            draining.set()
            if timeout is not None:
                timeout = 0.01
        return real_join(thread, timeout)

    def slow_chat(*_args):
        started.set()
        release.wait(3)

    monkeypatch.setattr(threading.Thread, "join", accelerated_join)
    broker = MagicMock()
    records = [_good()]
    broker.poll.side_effect = lambda _: records.pop() if records else time.sleep(0.005)
    with (
        patch("src.kafka.consumer.Consumer", return_value=broker),
        patch.dict(consumer_mod.TOPIC_HANDLERS, {"chat.request": slow_chat}),
    ):
        task = asyncio.create_task(consumer_mod.start_kafka_consumer())
        try:
            assert await asyncio.to_thread(started.wait, 1)
            task.cancel()
            assert await asyncio.to_thread(draining.wait, 1)
            await asyncio.sleep(0.05)
            assert not task.done()
            broker.close.assert_not_called()
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
    assert task.cancelled()
    broker.close.assert_called_once()


def test_run_async_timeout_cancels_the_coroutine():
    loop = asyncio.new_event_loop()
    runner = threading.Thread(target=loop.run_forever, daemon=True)
    runner.start()
    side_effect = {"ran": False}

    async def slow():
        await asyncio.sleep(0.5)
        side_effect["ran"] = True  # e.g. writing chat history

    try:
        with patch("src.kafka.consumer.kafka_runtime.get_loop", return_value=loop):
            consumer_mod._request_ctx.deadline = time.monotonic() + 0.1
            try:
                with pytest.raises(TimeoutError):
                    consumer_mod._run_async(slow(), 30.0)
            finally:
                consumer_mod._request_ctx.deadline = None
        time.sleep(0.7)
        assert side_effect["ran"] is False
    finally:
        loop.call_soon_threadsafe(loop.stop)
        runner.join(timeout=2)
        loop.close()


def test_expired_deadline_does_not_start_work():
    coro_started = {"v": False}

    async def work():
        coro_started["v"] = True

    with patch("src.kafka.consumer.kafka_runtime.get_loop", return_value=MagicMock()):
        consumer_mod._request_ctx.deadline = time.monotonic() - 1
        try:
            with pytest.raises(consumer_mod.RequestExpired):
                consumer_mod._run_async(work(), 30.0)
        finally:
            consumer_mod._request_ctx.deadline = None
    assert coro_started["v"] is False


def test_chat_turns_of_one_session_do_not_overlap():
    active = {"n": 0, "max": 0}
    lock = threading.Lock()

    def turn():
        with consumer_mod._session_turn("s1") as ok:
            assert ok
            with lock:
                active["n"] += 1
                active["max"] = max(active["max"], active["n"])
            time.sleep(0.05)
            with lock:
                active["n"] -= 1

    threads = [threading.Thread(target=turn) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert active["max"] == 1
    assert "s1" not in consumer_mod._session_locks  # cleaned up


def test_readiness_follows_partition_assignment():
    consumer_mod._set_status(running=True, topics=["route.request", "chat.request"], assigned=set())
    assert consumer_mod.consumer_status()["ready"] is False
    p1, p2 = MagicMock(topic="route.request", partition=0), MagicMock(topic="chat.request", partition=0)
    consumer_mod._on_assign(None, [p1])
    assert consumer_mod.consumer_status()["ready"] is False
    consumer_mod._on_assign(None, [p2])
    assert consumer_mod.consumer_status()["ready"] is True
    consumer_mod._on_revoke(None, [p2])
    assert consumer_mod.consumer_status()["ready"] is False
    consumer_mod._set_status(running=False, topics=[], assigned=set())


@pytest.mark.asyncio
async def test_poll_thread_is_restarted_after_crash(monkeypatch):
    calls = {"n": 0}

    def flaky_loop():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("broker exploded")
        consumer_mod._stop_event.set()

    monkeypatch.setattr(consumer_mod, "_consumer_loop", flaky_loop)
    monkeypatch.setattr(consumer_mod, "_RESTART_BACKOFF_SECONDS", 0.01)
    await asyncio.wait_for(consumer_mod.start_kafka_consumer(), timeout=10)
    assert calls["n"] == 2
    assert consumer_mod.consumer_status()["restarts"] >= 1
