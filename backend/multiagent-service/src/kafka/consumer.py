"""
Kafka consumer for multiagent-service.

Subscription list is configurable via the `KAFKA_SUBSCRIBE_TOPICS` env var
(comma-separated). Handlers are registered in the `TOPIC_HANDLERS` dict —
new microservices can plug in by adding an entry without touching the
dispatcher loop.

Reliability model:
  - One poll thread only receives. Every message passes a per-message error
    boundary (undecodable key, tombstone / empty value, non-JSON or non-object
    payload, unknown topic) and is then handed to a bounded worker pool for
    its topic, so a slow chat turn can't hold up route or geocode requests.
    Pause only a full topic's partitions, not the shared poll thread.
  - Requests carry a deadline: Kafka record time + REQUEST_TTL_SECONDS (the
    main-service HTTP wait). Stale requests are dropped instead of answered
    after the caller gave up, which makes `auto.offset.reset=earliest` safe:
    a fresh consumer group picks up requests sent before its partitions were
    assigned (cold start) but ignores old backlog. Work that runs past the
    deadline is cancelled, so e.g. chat history is not written for a reply
    the user never received.
  - Chat turns of one session run one at a time, in arrival order.
  - `consumer_status()` exposes liveness + partition assignment for the
    readiness probe; `start_kafka_consumer` restarts the poll thread if it
    ever dies.
  - Logs carry ids, sizes and error classes — never message bodies, which can
    hold addresses, trips or chat text.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import json
import logging
import os
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable

from confluent_kafka import Consumer, KafkaError
from pydantic import ValidationError

from src.agents.geocoding import geocode_location
from src.agents.queue_event import QueueEvent
from src.agents.routing import plan_optimal_route
from src.kafka import runtime as kafka_runtime
from src.kafka.producer import publish_message

logger = logging.getLogger(__name__)


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


KAFKA_CONFIG = {
    "bootstrap.servers": os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092"),
    "group.id": os.getenv("KAFKA_CONSUMER_GROUP", "multiagent-service-group"),
    # Safe only together with the REQUEST_TTL_SECONDS stale-request drop.
    "auto.offset.reset": "earliest",
}

DEFAULT_SUBSCRIBE_TOPICS = "chat.request,route.request,geocode.request"

# How long the caller (main-service) waits for a reply, measured from the
# Kafka record timestamp. Keep in step with PendingRequestStore's timeout.
REQUEST_TTL_SECONDS = _env_float("REQUEST_TTL_SECONDS", 30.0)
# Reply must be published before the caller gives up; reserve this much.
REPLY_MARGIN_SECONDS = _env_float("REPLY_MARGIN_SECONDS", 2.0)

CHAT_TIMEOUT_SECONDS = _env_float("CHAT_TIMEOUT_SECONDS", 25.0)
ROUTE_TIMEOUT_SECONDS = _env_float("ROUTE_TIMEOUT_SECONDS", 10.0)
GEOCODE_TIMEOUT_SECONDS = _env_float("GEOCODE_TIMEOUT_SECONDS", 20.0)

ROUTE_MAX_TOP_K = 10  # same bound as PlanRouteInput.top_k and the REST API

# Worker threads per topic; unknown topics share the default.
_POOL_SIZES = {"chat.request": 4, "route.request": 4, "geocode.request": 2, "queue.event": 1}
_DEFAULT_POOL_SIZE = 2
_QUEUE_FACTOR = 2  # submitted-but-not-started work allowed per worker

_RESTART_BACKOFF_SECONDS = 5.0

_stop_event = threading.Event()


class RequestExpired(Exception):
    """The caller's deadline passed before the work could finish."""


# ---------- request context (per worker thread) ----------

_request_ctx = threading.local()


def _current_deadline() -> float | None:
    """Monotonic deadline of the request the current thread is serving."""
    return getattr(_request_ctx, "deadline", None)


def _remaining(default_timeout: float) -> float:
    """Seconds this step may take: min(default, time left until deadline)."""
    deadline = _current_deadline()
    if deadline is None:
        return default_timeout
    return min(default_timeout, deadline - time.monotonic())


# ---------- consumer status (readiness) ----------

_status_lock = threading.Lock()
_status: dict[str, Any] = {
    "running": False,
    "topics": [],
    "assigned": set(),
    "restarts": 0,
    "last_error": None,
}


def _set_status(**kwargs: Any) -> None:
    with _status_lock:
        _status.update(kwargs)


def consumer_status() -> dict[str, Any]:
    """Snapshot for health checks: running, subscribed topics, assigned
    partitions and whether every subscribed topic has at least one."""
    with _status_lock:
        assigned = sorted(_status["assigned"])
        topics = list(_status["topics"])
        running = bool(_status["running"])
        restarts = _status["restarts"]
        last_error = _status["last_error"]
    assigned_topics = {t for t, _p in assigned}
    return {
        "running": running,
        "topics": topics,
        "assigned_partitions": [f"{t}[{p}]" for t, p in assigned],
        "ready": running and bool(topics) and all(t in assigned_topics for t in topics),
        "restarts": restarts,
        "last_error": last_error,
    }


def _on_assign(_consumer, partitions) -> None:
    with _status_lock:
        for p in partitions:
            _status["assigned"].add((p.topic, p.partition))
    logger.info("[Kafka Consumer] partitions assigned: %d", len(partitions))


def _on_revoke(_consumer, partitions) -> None:
    with _status_lock:
        for p in partitions:
            _status["assigned"].discard((p.topic, p.partition))
    logger.info("[Kafka Consumer] partitions revoked: %d", len(partitions))


# ---------- helpers ----------


def _resolve_topics() -> list[str]:
    """Parse KAFKA_SUBSCRIBE_TOPICS env var into a clean list of topic names."""
    raw = os.getenv("KAFKA_SUBSCRIBE_TOPICS", "")
    if not raw or not raw.strip():
        raw = DEFAULT_SUBSCRIBE_TOPICS
    topics = [t.strip() for t in raw.split(",") if t.strip()]
    if not topics:
        topics = [t.strip() for t in DEFAULT_SUBSCRIBE_TOPICS.split(",") if t.strip()]
    return topics


def _run_async(coro, default_timeout: float = 30.0):
    """Run an async coroutine on the FastAPI event loop and wait for it.

    Waits at most min(default_timeout, time left before the request deadline).
    On timeout the task is cancelled on the loop (so it stops consuming
    resources and skips any side effects after its current await) and
    TimeoutError is raised. Raises RuntimeError if the loop isn't wired up.
    """
    loop = kafka_runtime.get_loop()
    if loop is None:
        coro.close()
        raise RuntimeError("event loop not initialised on kafka_runtime")
    timeout = _remaining(default_timeout)
    if timeout <= 0:
        coro.close()
        raise RequestExpired("request deadline already passed")
    future = asyncio.run_coroutine_threadsafe(coro, loop)
    try:
        return future.result(timeout=timeout)
    except concurrent.futures.TimeoutError:
        future.cancel()
        raise TimeoutError(f"timed out after {timeout:.1f}s") from None


_session_locks: dict[str, list] = {}  # session_id -> [Lock, users]
_session_locks_guard = threading.Lock()


@contextmanager
def _session_turn(session_id: str | None):
    """Serialise chat turns of one session (history must see turns in order).

    Yields True when the turn may run, False if the session stayed busy until
    the request deadline.
    """
    if not session_id:
        yield True
        return
    with _session_locks_guard:
        entry = _session_locks.setdefault(session_id, [threading.Lock(), 0])
        entry[1] += 1
    acquired = False
    try:
        wait = _remaining(CHAT_TIMEOUT_SECONDS)
        acquired = wait > 0 and entry[0].acquire(timeout=wait)
        yield acquired
    finally:
        if acquired:
            entry[0].release()
        with _session_locks_guard:
            entry[1] -= 1
            if entry[1] == 0 and _session_locks.get(session_id) is entry:
                del _session_locks[session_id]


# ---------- handlers ----------

CHAT_BUSY_REPLY = "目前服務忙線，請稍後再試。"


def handle_chat_request(key: str, data: dict):
    """Forward a chat request to the ChatAgent and publish the reply."""
    correlation_id = data.get("correlation_id", key)
    session_id = data.get("session_id", "")
    content = data.get("content", "")
    if not isinstance(content, str):
        content = str(content)

    logger.info(
        "[Chat Handler] correlation_id=%s has_session=%s content_chars=%d",
        correlation_id, bool(session_id), len(content),
    )

    chat_agent = kafka_runtime.get_chat_agent()
    if chat_agent is None:
        reply = "[Multiagent Service] 收到您的訊息，但 chat agent 尚未啟動。"
        route_payload = None
    else:
        with _session_turn(session_id or None) as may_run:
            if not may_run:
                logger.warning(
                    "[Chat Handler] correlation_id=%s session busy until deadline", correlation_id,
                )
                reply, route_payload = CHAT_BUSY_REPLY, None
            else:
                try:
                    result = _run_async(
                        chat_agent.agenerate(content, session_id=session_id or None),
                        CHAT_TIMEOUT_SECONDS,
                    )
                    reply = result.get("reply", "")
                    route_payload = result.get("route_payload")
                except Exception as exc:
                    logger.warning(
                        "[Chat Handler] correlation_id=%s agent failed: %s",
                        correlation_id, type(exc).__name__,
                    )
                    reply = CHAT_BUSY_REPLY
                    route_payload = None

    value: dict = {
        "correlation_id": correlation_id,
        "reply": reply,
        "suggested_actions": ["查看即時路況", "規劃路線", "查詢停車位"],
    }
    if route_payload is not None:
        value["route_payload"] = route_payload

    publish_message(topic="chat.response", key=correlation_id, value=value)


def handle_route_request(key: str, data: dict):
    """Handle a route request by running A* on the in-memory RoadGraph.

    Expected payload fields: origin_lat, origin_lng, dest_lat, dest_lng,
    optional top_k (clamped to 1..10) and user_id (Phase-2 hook).
    """
    correlation_id = data.get("correlation_id", key)
    try:
        origin_lat = float(data["origin_lat"])
        origin_lng = float(data["origin_lng"])
        dest_lat = float(data["dest_lat"])
        dest_lng = float(data["dest_lng"])
    except (KeyError, TypeError, ValueError) as e:
        publish_message(
            topic="route.response",
            key=correlation_id,
            value={
                "correlation_id": correlation_id,
                "error": f"invalid payload: {e}",
                "routes": [],
                "queue_baseline": None,
                "endpoint_adjustments": [],
            },
        )
        return

    user_id = data.get("user_id")

    # Optional top_k; default to plan_optimal_route's own default (3).
    # Coerced to int and clamped to 1..ROUTE_MAX_TOP_K so a malformed value
    # can neither disable planning nor request unbounded work.
    raw_top_k = data.get("top_k")
    top_k: int | None = None
    if raw_top_k is not None:
        try:
            top_k = min(ROUTE_MAX_TOP_K, max(1, int(raw_top_k)))
        except (TypeError, ValueError, OverflowError):
            top_k = None

    graph = kafka_runtime.get_graph()
    loop = kafka_runtime.get_loop()
    session_factory = kafka_runtime.get_session_factory()
    weight_provider = kafka_runtime.get_weight_provider()

    if graph is None or loop is None or session_factory is None:
        publish_message(
            topic="route.response",
            key=correlation_id,
            value={
                "correlation_id": correlation_id,
                "error": "service not ready: graph/runtime uninitialised",
                "routes": [],
                "queue_baseline": None,
                "endpoint_adjustments": [],
            },
        )
        return

    async def _run() -> dict:
        async with session_factory() as session:
            kwargs: dict = {"user_id": user_id}
            if top_k is not None:
                kwargs["k"] = top_k
            return await plan_optimal_route(
                session, graph, weight_provider,
                origin_lat, origin_lng, dest_lat, dest_lng,
                **kwargs,
            )

    timeout = _remaining(ROUTE_TIMEOUT_SECONDS)
    if timeout <= 0:
        raise RequestExpired("route request deadline already passed")
    future = asyncio.run_coroutine_threadsafe(_run(), loop)
    try:
        result = future.result(timeout=timeout)
    except Exception as e:
        future.cancel()
        # `error` is shown to the user as is: details such as SQL go to the log only.
        if isinstance(e, concurrent.futures.TimeoutError):
            reason = "timed out"
            logger.warning("[Route Handler] correlation_id=%s timed out", correlation_id)
        else:
            reason = "internal error"
            logger.error("[Route Handler] correlation_id=%s failed: %s", correlation_id, e)
        publish_message(
            topic="route.response",
            key=correlation_id,
            value={
                "correlation_id": correlation_id,
                "error": f"routing failed: {reason}",
                "routes": [],
                "queue_baseline": None,
                "endpoint_adjustments": [],
            },
        )
        return

    publish_message(
        topic="route.response",
        key=correlation_id,
        value={"correlation_id": correlation_id, "queue_baseline": None, **result},
    )


def handle_geocode_request(key: str, data: dict):
    """Forward a geocode request to `agents/geocoding.py` and publish results.

    Required fields: `query`. Optional: `city_hint`, `limit` (default 5, clamped
    to <=10 by the geocoding module). Missing or blank query → empty results +
    `error="query is required"`. Upstream errors → empty results +
    `error="<msg>"` (never crash the consumer thread).
    """
    correlation_id = data.get("correlation_id", key)
    raw_query = data.get("query")
    query = (raw_query or "").strip() if isinstance(raw_query, str) else ""

    if not query:
        publish_message(
            topic="geocode.response",
            key=correlation_id,
            value={
                "correlation_id": correlation_id,
                "results": [],
                "error": "query is required",
            },
        )
        return

    raw_hint = data.get("city_hint")
    city_hint = raw_hint.strip() if isinstance(raw_hint, str) and raw_hint.strip() else None

    raw_limit = data.get("limit", 5)
    try:
        limit = int(raw_limit) if raw_limit is not None else 5
    except (TypeError, ValueError):
        limit = 5

    try:
        results = _run_async(
            geocode_location(query, city_hint=city_hint, limit=limit),
            GEOCODE_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        logger.warning(
            "geocode_location failed for correlation_id=%s: %s",
            correlation_id, type(exc).__name__,
        )
        publish_message(
            topic="geocode.response",
            key=correlation_id,
            value={
                "correlation_id": correlation_id,
                "results": [],
                "error": f"upstream geocoding error: {exc}",
            },
        )
        return

    publish_message(
        topic="geocode.response",
        key=correlation_id,
        value={
            "correlation_id": correlation_id,
            "results": results,
        },
    )


def handle_queue_event(key: str, data: dict) -> None:
    """Validate off-loop; evaluate freshness only when the event is applied."""
    try:
        event = QueueEvent.model_validate(data)
    except ValidationError as exc:
        fields = "; ".join(
            f"{'.'.join(map(str, err['loc']))}: {err['msg']}"
            for err in exc.errors(include_input=False, include_url=False)
        )
        logger.warning("Invalid queue.event key=%r: %s", key, fields)
        return
    if key != event.camera_id:
        logger.warning("queue.event key=%r does not match camera_id", key)
        return

    async def apply():
        provider = kafka_runtime.get_weight_provider()
        if provider is None:
            logger.warning("queue.event key=%r before weight provider ready", key)
            return
        provider.handle_event(event)

    _run_async(apply())


# Registry of topic → handler. New microservices plug in by adding an entry here
# (and including the topic in KAFKA_SUBSCRIBE_TOPICS).
TOPIC_HANDLERS = {
    "chat.request": handle_chat_request,
    "route.request": handle_route_request,
    "geocode.request": handle_geocode_request,
    "queue.event": handle_queue_event,
}


# ---------- dispatcher ----------


def _record_deadline(msg) -> float | None:
    """Monotonic deadline derived from the record timestamp, or None when the
    record carries no usable timestamp (then only per-step timeouts apply)."""
    if not msg.topic().endswith(".request"):
        return None
    try:
        ts_type, ts_ms = msg.timestamp()
    except Exception:
        return None
    if not isinstance(ts_ms, (int, float)) or ts_type == 0 or ts_ms <= 0:
        return None
    age = time.time() - ts_ms / 1000.0
    return time.monotonic() + (REQUEST_TTL_SECONDS - REPLY_MARGIN_SECONDS) - max(age, 0.0)


def _decode(msg) -> tuple[str, dict] | None:
    """Per-message error boundary. Returns (key, payload) or None to skip."""
    topic = msg.topic()
    invalid_payload = logger.warning if topic == "queue.event" else logger.error
    raw_key = msg.key()
    if raw_key is None:
        key = ""
    elif isinstance(raw_key, bytes):
        try:
            key = raw_key.decode("utf-8")
        except UnicodeDecodeError:
            logger.warning("Invalid %s key=%r: expected UTF-8", topic, raw_key)
            return None
    else:
        key = str(raw_key)

    raw_value = msg.value()
    if not raw_value:
        logger.warning(
            "[Kafka Consumer] skipping empty/tombstone message on topic=%s key=%s", topic, key,
        )
        return None
    try:
        value = json.loads(raw_value.decode("utf-8"))
    except (ValueError, AttributeError, RecursionError) as exc:
        invalid_payload(
            "[Kafka Consumer] failed to decode message payload on topic=%s key=%r: %s (%d bytes)",
            topic, key, type(exc).__name__, len(raw_value),
        )
        return None
    if not isinstance(value, dict):
        invalid_payload(
            "[Kafka Consumer] failed to decode message on topic=%s key=%r: "
            "payload is %s, expected a JSON object",
            topic, key, type(value).__name__,
        )
        return None
    return key, value


def _invoke(handler: Callable, topic: str, key: str, value: dict, deadline: float | None):
    _request_ctx.deadline = deadline
    try:
        if deadline is not None and time.monotonic() >= deadline:
            logger.warning(
                "[Kafka Consumer] dropping expired request topic=%s key=%s", topic, key,
            )
            return
        handler(key, value)
    except RequestExpired:
        logger.warning("[Kafka Consumer] request expired topic=%s key=%s", topic, key)
    except Exception as exc:  # never let a handler kill a worker
        logger.exception(
            "[Kafka Consumer] handler for topic=%s key=%s raised %s", topic, key, exc,
        )
    finally:
        _request_ctx.deadline = None


class _TopicPools:
    """One bounded ThreadPoolExecutor per topic."""

    def __init__(self) -> None:
        self._pools: dict[str, tuple[concurrent.futures.ThreadPoolExecutor, threading.BoundedSemaphore]] = {}
        self._paused: set[tuple[str, int]] = set()

    def on_revoke(self, consumer, partitions) -> None:
        # A partition can come back in the next generation without its old pause.
        self._paused.difference_update((p.topic, p.partition) for p in partitions)
        _on_revoke(consumer, partitions)

    def apply_backpressure(self, consumer) -> bool:
        """Pause before polling the next record so the backlog stays in Kafka.

        Only the poll thread acquires slots and changes partition state. Workers
        release capacity; a short poll while paused notices it promptly.
        """
        full = set()
        for topic, (_, slots) in self._pools.items():
            if slots.acquire(blocking=False):
                slots.release()
            else:
                full.add(topic)
        if not full and not self._paused:
            return False
        assigned = {(p.topic, p.partition): p for p in consumer.assignment()}
        blocked = {key for key in assigned if key[0] in full}
        pause = blocked - self._paused
        resume = (self._paused - blocked) & assigned.keys()
        if pause:
            consumer.pause([assigned[key] for key in pause])
        if resume:
            consumer.resume([assigned[key] for key in resume])
        self._paused = blocked
        return bool(blocked)

    def _pool(self, topic: str):
        if topic not in self._pools:
            size = _POOL_SIZES.get(topic, _DEFAULT_POOL_SIZE)
            self._pools[topic] = (
                concurrent.futures.ThreadPoolExecutor(
                    max_workers=size, thread_name_prefix=f"kafka-{topic}",
                ),
                threading.BoundedSemaphore(size * _QUEUE_FACTOR),
            )
        return self._pools[topic]

    def submit(self, topic: str, fn: Callable, *args) -> bool:
        executor, slots = self._pool(topic)
        # A rebalance during poll can still deliver an already-fetched message.
        # Keep the bound rather than dropping that record or growing the queue.
        while not slots.acquire(timeout=0.5):
            if _stop_event.is_set():
                return False

        def run():
            try:
                fn(*args)
            finally:
                slots.release()

        executor.submit(run)
        return True

    def shutdown(self) -> None:
        for executor, _slots in self._pools.values():
            executor.shutdown(wait=True)


def _consumer_loop():
    """Blocking poll loop that runs in a dedicated thread."""
    consumer = Consumer(KAFKA_CONFIG)
    topics = _resolve_topics()
    pools = _TopicPools()
    _set_status(running=True, topics=topics, assigned=set(), last_error=None)
    try:
        consumer.subscribe(topics, on_assign=_on_assign, on_revoke=pools.on_revoke)
        logger.info("[Kafka Consumer] Subscribed to topics: %s", topics)
        while not _stop_event.is_set():
            paused = pools.apply_backpressure(consumer)
            msg = consumer.poll(0.05 if paused else 1.0)

            if msg is None:
                continue
            try:
                if msg.error():
                    if msg.error().code() == KafkaError._PARTITION_EOF:
                        continue
                    logger.error("[Kafka Consumer] Kafka error: %s", msg.error())
                    continue

                topic = msg.topic()
                decoded = _decode(msg)
                if decoded is None:
                    continue
                key, value = decoded

                handler = TOPIC_HANDLERS.get(topic)
                if handler is None:
                    logger.warning(
                        "[Kafka Consumer] no handler registered for topic=%s key=%s — skipping",
                        topic, key,
                    )
                    continue

                deadline = _record_deadline(msg)
                if deadline is not None and time.monotonic() >= deadline:
                    logger.warning(
                        "[Kafka Consumer] dropping stale request topic=%s key=%s", topic, key,
                    )
                    continue

                pools.submit(topic, _invoke, handler, topic, key, value, deadline)
            except Exception as exc:  # last-resort boundary: skip the message
                logger.exception("[Kafka Consumer] failed to dispatch message: %s", exc)
                continue
    finally:
        _set_status(running=False, assigned=set())
        pools.shutdown()
        consumer.close()
        logger.info("[Kafka Consumer] Closed.")


async def start_kafka_consumer():
    """Run the consumer in a dedicated thread (confluent_kafka is not
    async-safe) and restart it if it dies unexpectedly."""
    _stop_event.clear()
    thread: threading.Thread | None = None
    try:
        while not _stop_event.is_set():
            failure: list[BaseException] = []

            def target():
                try:
                    _consumer_loop()
                except BaseException as exc:  # recorded, then restarted
                    failure.append(exc)

            thread = threading.Thread(target=target, daemon=True, name="kafka-consumer")
            thread.start()
            logger.info("[Kafka Consumer] Thread started.")
            while thread.is_alive():
                await asyncio.sleep(1)
            if _stop_event.is_set():
                break
            reason = type(failure[0]).__name__ if failure else "exited"
            with _status_lock:
                _status["restarts"] += 1
                _status["last_error"] = reason
            logger.error(
                "[Kafka Consumer] poll thread stopped (%s); restarting in %.0fs",
                reason, _RESTART_BACKOFF_SECONDS,
            )
            await asyncio.sleep(_RESTART_BACKOFF_SECONDS)
    except asyncio.CancelledError:
        logger.info("[Kafka Consumer] Shutting down...")
        _stop_event.set()
        if thread is not None:
            # Keep the loop and runtime available until the consumer has drained
            # its bounded handlers and closed. A chat turn alone may outlast 10s.
            await asyncio.to_thread(thread.join)
        raise
