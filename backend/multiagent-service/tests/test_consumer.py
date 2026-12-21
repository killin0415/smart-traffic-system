"""Unit tests for the Kafka consumer handlers."""
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.kafka import consumer
from tests.queue_samples import event

from src.kafka.consumer import (
    handle_chat_request,
    handle_route_request,
    TOPIC_HANDLERS,
)


class TestTopicHandlerRegistry:
    """Handler registry should cover the default subscribe list."""

    def test_chat_request_registered(self):
        assert "chat.request" in TOPIC_HANDLERS

    def test_route_request_registered(self):
        assert "route.request" in TOPIC_HANDLERS

    def test_traffic_metrics_not_registered(self):
        # Queue events are not a revival of the legacy full-graph replacement topic.
        assert "traffic.metrics" not in TOPIC_HANDLERS

    def test_queue_has_one_worker_and_is_opt_in(self):
        assert TOPIC_HANDLERS["queue.event"] is consumer.handle_queue_event
        assert consumer._POOL_SIZES["queue.event"] == 1
        assert consumer.DEFAULT_SUBSCRIBE_TOPICS == "chat.request,route.request,geocode.request"


class TestHandleChatRequest:
    """Chat handler should publish a reply to chat.response.

    Without a chat agent in runtime it falls back to a stub message; the
    full agent flow is exercised in `test_chat_agent.py`.
    """

    @patch("src.kafka.consumer.kafka_runtime.get_chat_agent", return_value=None)
    @patch("src.kafka.consumer.publish_message")
    def test_should_publish_reply_to_chat_response_topic(self, mock_publish, _agent):
        data = {
            "correlation_id": "corr-1",
            "session_id": "sess-1",
            "content": "你好",
        }

        handle_chat_request("corr-1", data)

        mock_publish.assert_called_once()
        call_kwargs = mock_publish.call_args.kwargs
        assert call_kwargs["topic"] == "chat.response"
        assert call_kwargs["key"] == "corr-1"

    @patch("src.kafka.consumer.kafka_runtime.get_chat_agent", return_value=None)
    @patch("src.kafka.consumer.publish_message")
    def test_reply_should_contain_required_fields(self, mock_publish, _agent):
        data = {"correlation_id": "c2", "session_id": "s2", "content": "test message"}

        handle_chat_request("c2", data)

        value = mock_publish.call_args.kwargs["value"]
        assert "correlation_id" in value
        assert "reply" in value
        assert "suggested_actions" in value
        assert isinstance(value["suggested_actions"], list)

    @patch("src.kafka.consumer.kafka_runtime.get_chat_agent", return_value=None)
    @patch("src.kafka.consumer.publish_message")
    def test_uses_key_as_fallback_correlation_id(self, mock_publish, _agent):
        data = {"session_id": "s1", "content": "hi"}  # no correlation_id

        handle_chat_request("fallback-key", data)

        value = mock_publish.call_args.kwargs["value"]
        assert value["correlation_id"] == "fallback-key"

    @patch("src.kafka.consumer.kafka_runtime.get_chat_agent", return_value=None)
    @patch("src.kafka.consumer.publish_message")
    def test_route_payload_omitted_when_no_route_intent(self, mock_publish, _agent):
        # Stub agent (None) → no route_payload in the response value.
        handle_chat_request("c3", {"correlation_id": "c3", "content": "hi"})

        value = mock_publish.call_args.kwargs["value"]
        assert "route_payload" not in value

    @patch("src.kafka.consumer._run_async")
    @patch("src.kafka.consumer.kafka_runtime.get_chat_agent")
    @patch("src.kafka.consumer.publish_message")
    def test_forwards_session_id_to_chat_agent(self, _mock_publish, mock_get_agent, mock_run_async):
        mock_chat_agent = MagicMock()
        mock_chat_agent.agenerate = AsyncMock(return_value={"reply": "ok", "route_payload": None})
        mock_get_agent.return_value = mock_chat_agent
        mock_run_async.side_effect = _run_coro_immediately

        handle_chat_request("c1", {"correlation_id": "c1", "session_id": "s1", "content": "hi"})

        assert mock_chat_agent.agenerate.await_args.kwargs["session_id"] == "s1"
        mock_chat_agent.agenerate.assert_awaited_once_with("hi", session_id="s1")

    @patch("src.kafka.consumer._run_async")
    @patch("src.kafka.consumer.kafka_runtime.get_chat_agent")
    @patch("src.kafka.consumer.publish_message")
    def test_missing_session_id_forwards_none_to_chat_agent(self, _mock_publish, mock_get_agent, mock_run_async):
        mock_chat_agent = MagicMock()
        mock_chat_agent.agenerate = AsyncMock(return_value={"reply": "ok", "route_payload": None})
        mock_get_agent.return_value = mock_chat_agent
        mock_run_async.side_effect = _run_coro_immediately

        handle_chat_request("c-missing", {"correlation_id": "c-missing", "content": "hi"})

        assert mock_chat_agent.agenerate.await_args.kwargs["session_id"] is None
        mock_chat_agent.agenerate.assert_awaited_once_with("hi", session_id=None)

    @patch("src.kafka.consumer._run_async")
    @patch("src.kafka.consumer.kafka_runtime.get_chat_agent")
    @patch("src.kafka.consumer.publish_message")
    def test_empty_session_id_forwards_none_to_chat_agent(self, _mock_publish, mock_get_agent, mock_run_async):
        mock_chat_agent = MagicMock()
        mock_chat_agent.agenerate = AsyncMock(return_value={"reply": "ok", "route_payload": None})
        mock_get_agent.return_value = mock_chat_agent
        mock_run_async.side_effect = _run_coro_immediately

        handle_chat_request("c-empty", {"correlation_id": "c-empty", "session_id": "", "content": "hi"})

        assert mock_chat_agent.agenerate.await_args.kwargs["session_id"] is None
        mock_chat_agent.agenerate.assert_awaited_once_with("hi", session_id=None)


class TestHandleRouteRequest:
    """Route handler runs A* against the in-memory RoadGraph.

    At unit-test time neither the graph nor the event loop are initialised, so
    we verify the error-path contract; integration testing with a live graph
    is covered elsewhere (A* has its own unit tests).
    """

    @patch("src.kafka.consumer.publish_message")
    def test_should_publish_to_route_response_topic(self, mock_publish):
        data = {
            "correlation_id": "r1",
            "origin_lat": 25.04,
            "origin_lng": 121.51,
            "dest_lat": 25.05,
            "dest_lng": 121.52,
        }

        handle_route_request("r1", data)

        mock_publish.assert_called_once()
        assert mock_publish.call_args.kwargs["topic"] == "route.response"

    @patch("src.kafka.consumer.publish_message")
    def test_response_always_includes_correlation_id_and_routes(self, mock_publish):
        data = {
            "correlation_id": "r2",
            "origin_lat": 25.04,
            "origin_lng": 121.51,
            "dest_lat": 25.05,
            "dest_lng": 121.52,
        }

        handle_route_request("r2", data)

        value = mock_publish.call_args.kwargs["value"]
        assert value["correlation_id"] == "r2"
        assert "routes" in value
        assert "not ready" in value["error"]
        assert value["queue_baseline"] is None

    @patch("src.kafka.consumer.publish_message")
    def test_invalid_payload_reports_error(self, mock_publish):
        # Missing origin_lat / etc. should not crash the consumer.
        handle_route_request("r3", {"correlation_id": "r3"})

        value = mock_publish.call_args.kwargs["value"]
        assert value["routes"] == []
        assert "error" in value
        assert value["queue_baseline"] is None

    def test_planning_exception_hides_details_but_logs_them(self, caplog):
        # The frontend shows `error` as is, so a database error must not reach it.
        def fail(coro, loop):
            coro.close()
            future = MagicMock()
            future.result.side_effect = RuntimeError("SELECT secret FROM speed_camera")
            return future

        with (
            patch.object(consumer, "kafka_runtime") as runtime,
            patch.object(consumer, "publish_message") as publish,
            patch("asyncio.run_coroutine_threadsafe", side_effect=fail),
        ):
            _wire_runtime_for_route_test(runtime)
            handle_route_request("r4", {
                "origin_lat": 25, "origin_lng": 121, "dest_lat": 26, "dest_lng": 122,
            })
        value = publish.call_args.kwargs["value"]
        assert value["routes"] == []
        assert value["error"] == "routing failed: internal error"
        assert value["queue_baseline"] is None
        assert "SELECT secret FROM speed_camera" in caplog.text


def _wire_runtime_for_route_test(monkeypatch_runtime: MagicMock) -> MagicMock:
    """Mock kafka_runtime so handle_route_request reaches the plan_optimal_route call.

    Returns the mock_plan_optimal_route (AsyncMock) you can inspect.
    """
    graph = MagicMock()
    graph.nodes = {1: object()}  # truthy
    monkeypatch_runtime.get_graph.return_value = graph
    monkeypatch_runtime.get_loop.return_value = MagicMock()
    monkeypatch_runtime.get_weight_provider.return_value = None

    async def _aenter(_self):
        return MagicMock()

    async def _aexit(_self, *_a):
        return False

    session_cm = MagicMock()
    session_cm.__aenter__ = _aenter
    session_cm.__aexit__ = _aexit
    session_factory = MagicMock(return_value=session_cm)
    monkeypatch_runtime.get_session_factory.return_value = session_factory


def _make_run_coro_executor(captured_result):
    """asyncio.run_coroutine_threadsafe replacement that executes the coro
    on a fresh loop and wraps the result in a Future-like mock."""

    def fake(coro, _loop):
        loop = asyncio.new_event_loop()
        try:
            result = loop.run_until_complete(coro)
        finally:
            loop.close()
        captured_result.append(result)
        fut = MagicMock()
        fut.result.return_value = result
        return fut

    return fake


def _run_coro_immediately(coro, *_args, **_kwargs):
    """Execute a coroutine so AsyncMock.await_args is populated in handler tests."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class TestRouteTopKPropagation:
    """top_k from `route.request` SHALL reach plan_optimal_route's `k` kwarg."""

    @patch("asyncio.run_coroutine_threadsafe")
    @patch("src.kafka.consumer.plan_optimal_route", new_callable=AsyncMock)
    @patch("src.kafka.consumer.kafka_runtime")
    @patch("src.kafka.consumer.publish_message")
    def test_top_k_propagates_to_plan_optimal_route(
        self, mock_publish, mock_runtime, mock_plan, mock_run_coro,
    ):
        mock_plan.return_value = {"routes": [], "error": None}
        _wire_runtime_for_route_test(mock_runtime)
        mock_run_coro.side_effect = _make_run_coro_executor([])

        handle_route_request("r-tk", {
            "correlation_id": "r-tk",
            "origin_lat": 25.04, "origin_lng": 121.51,
            "dest_lat": 25.05, "dest_lng": 121.52,
            "top_k": 5,
        })

        mock_plan.assert_called_once()
        assert mock_plan.call_args.kwargs["k"] == 5
        assert mock_publish.call_args.kwargs["value"]["queue_baseline"] is None

    @patch("asyncio.run_coroutine_threadsafe")
    @patch("src.kafka.consumer.plan_optimal_route", new_callable=AsyncMock)
    @patch("src.kafka.consumer.kafka_runtime")
    @patch("src.kafka.consumer.publish_message")
    def test_top_k_absent_uses_plan_optimal_route_default(
        self, mock_publish, mock_runtime, mock_plan, mock_run_coro,
    ):
        mock_plan.return_value = {"routes": [], "error": None}
        _wire_runtime_for_route_test(mock_runtime)
        mock_run_coro.side_effect = _make_run_coro_executor([])

        handle_route_request("r-default", {
            "correlation_id": "r-default",
            "origin_lat": 25.04, "origin_lng": 121.51,
            "dest_lat": 25.05, "dest_lng": 121.52,
        })

        mock_plan.assert_called_once()
        # No `k` kwarg → plan_optimal_route uses its own default (DEFAULT_TOP_K)
        assert "k" not in mock_plan.call_args.kwargs

    @patch("asyncio.run_coroutine_threadsafe")
    @patch("src.kafka.consumer.plan_optimal_route", new_callable=AsyncMock)
    @patch("src.kafka.consumer.kafka_runtime")
    @patch("src.kafka.consumer.publish_message")
    def test_top_k_zero_clamps_to_one(
        self, mock_publish, mock_runtime, mock_plan, mock_run_coro,
    ):
        mock_plan.return_value = {"routes": [], "error": None}
        _wire_runtime_for_route_test(mock_runtime)
        mock_run_coro.side_effect = _make_run_coro_executor([])

        handle_route_request("r-clamp", {
            "correlation_id": "r-clamp",
            "origin_lat": 25.04, "origin_lng": 121.51,
            "dest_lat": 25.05, "dest_lng": 121.52,
            "top_k": 0,
        })

        assert mock_plan.call_args.kwargs["k"] == 1

    @patch("asyncio.run_coroutine_threadsafe")
    @patch("src.kafka.consumer.plan_optimal_route", new_callable=AsyncMock)
    @patch("src.kafka.consumer.kafka_runtime")
    @patch("src.kafka.consumer.publish_message")
    def test_top_k_garbage_falls_back_to_default(
        self, mock_publish, mock_runtime, mock_plan, mock_run_coro,
    ):
        mock_plan.return_value = {"routes": [], "error": None}
        _wire_runtime_for_route_test(mock_runtime)
        mock_run_coro.side_effect = _make_run_coro_executor([])

        handle_route_request("r-garbage", {
            "correlation_id": "r-garbage",
            "origin_lat": 25.04, "origin_lng": 121.51,
            "dest_lat": 25.05, "dest_lng": 121.52,
            "top_k": "not-an-int",
        })

        # Garbage top_k → treated as missing → no `k` kwarg
        assert "k" not in mock_plan.call_args.kwargs


@pytest.fixture
def queue_handler(monkeypatch):
    provider = MagicMock()
    monkeypatch.setattr(consumer.kafka_runtime, "get_weight_provider", lambda: provider)
    monkeypatch.setattr(consumer, "_run_async", MagicMock(side_effect=_run_coro_immediately))
    return provider.handle_event


@pytest.mark.parametrize("state", ["clear", "queued", "congested", "offline"])
def test_accepts_complete_events_on_loop(queue_handler, state):
    body = event(state=state, seconds=None)
    body["observed_at"] = body["observed_at"].replace("+00:00", "Z")
    consumer.handle_queue_event("A", body)
    consumer._run_async.assert_called_once()
    queue_handler.assert_called_once()
    value = queue_handler.call_args.args[0]
    assert value.state == state and value.observed_at == body["observed_at"]


def assert_rejected(handler, caplog, body, field):
    consumer.handle_queue_event("A", body)
    handler.assert_not_called()
    consumer._run_async.assert_not_called()
    assert any(
        record.levelname == "WARNING" and "A" in record.message and field in record.message
        for record in caplog.records
    ), caplog.text


@pytest.mark.parametrize("field", list(event()))
def test_queue_event_each_field_required(queue_handler, caplog, field):
    body = event()
    del body[field]
    assert_rejected(queue_handler, caplog, body, field)


@pytest.mark.parametrize("field", list(event()["cycles"][0]))
def test_queue_cycle_each_field_required(queue_handler, caplog, field):
    body = event()
    del body["cycles"][1][field]
    assert_rejected(queue_handler, caplog, body, field)


@pytest.mark.parametrize(("field", "value"), [
    ("camera_id", "B"), ("camera_id", ""), ("camera_id", 3),
    ("name", None), ("name", " \t "), ("name", "\ud800"), ("latitude", True), ("latitude", "25"),
    ("latitude", 91), ("longitude", -181), ("longitude", float("nan")),
    ("approach_bearing_deg", -1), ("approach_bearing_deg", 360),
    ("state", "stale"), ("state", "idle"), ("state", None),
    ("consecutive_uncleared", 1), ("consecutive_uncleared", -1), ("consecutive_uncleared", 2.0),
    ("consecutive_uncleared", True), ("consecutive_uncleared", 2**31),
    ("cycle_length_s", False), ("cycle_length_s", 0),
    ("cycle_length_s", -1), ("cycle_length_s", float("inf")), ("source", "idle"),
    ("reason", "stopped"), ("cycles", []), ("cycles", [None]), ("cycles", {}),
    ("snapshot_url", None), ("snapshot_url", ""), ("snapshot_url", "https://bad.example/pic"),
    ("snapshot_url", "/cctv/cameras/B/snapshot.jpg"), ("snapshot_url", "/cctv/cameras/A/snapshot.jpg?x=1"),
    ("observed_at", "bad"), ("observed_at", "2026-05-01T08:00:00"),
    ("observed_at", "2026-05-01T16:00:00+08:00"), ("observed_at", 1),
    ("observed_at", "2026-05-01T08:00:01Z"),
])
def test_queue_event_invalid_top_level(queue_handler, caplog, field, value):
    body = event()
    body[field] = value
    assert_rejected(queue_handler, caplog, body, field)


@pytest.mark.parametrize("cid", [".", "..", "A b", "a/b", "a\\b", "a?b", "a#b", "a%b"])
def test_camera_id_must_be_safe_even_when_key_and_path_match(queue_handler, caplog, cid):
    consumer.handle_queue_event(cid, event(camera=cid))
    queue_handler.assert_not_called()
    consumer._run_async.assert_not_called()
    assert "camera_id" in caplog.text


@pytest.mark.parametrize(("field", "value"), [
    ("green_start", "2026-05-01T07:59:59"), ("green_end", "bad"),
    ("green_start", "2026-05-01T08:00:00Z"), ("green_start", "2026-05-01T07:57:59Z"),
    ("green_start", "2026-05-01T15:59:30+08:00"), ("green_end", "2026-05-01T08:00:01Z"),
    ("queued_at_green_start", -1), ("crossed_during_green", 2),
    ("remaining_at_green_end", True), ("remaining_at_green_end", 2.1),
    ("uncleared", False), ("uncleared", 1),
])
def test_queue_cycle_invalid(queue_handler, caplog, field, value):
    body = event()
    body["cycles"][1][field] = value
    assert_rejected(queue_handler, caplog, body, "green_end" if field == "green_end" else "cycles")


@pytest.mark.parametrize(("state", "changes", "field"), [
    ("congested", {"cycles": event(state="queued")["cycles"]}, "cycles"),
    ("queued", {"cycles": event()["cycles"]}, "cycles"),
    ("clear", {"cycles": event(state="queued")["cycles"]}, "cycles"),
    ("offline", {"cycles": event()["cycles"]}, "cycles"),
    ("offline", {"cycle_length_s": 30}, "cycle_length_s"),
    ("offline", {"consecutive_uncleared": 1}, "consecutive_uncleared"),
    ("offline", {"snapshot_url": event()["snapshot_url"]}, "snapshot_url"),
    ("offline", {"reason": None}, "reason"),
    ("offline", {"reason": "unknown"}, "reason"),
])
def test_event_state_invariants(queue_handler, caplog, state, changes, field):
    assert_rejected(queue_handler, caplog, {**event(state=state), **changes}, field)


def test_empty_queue_cannot_be_uncleared(queue_handler, caplog):
    body = event()
    body["cycles"][0].update(queued_at_green_start=0, crossed_during_green=0, remaining_at_green_end=0)
    assert_rejected(queue_handler, caplog, body, "uncleared")


def test_cycle_counts_must_fit_the_http_gateway_dto(queue_handler, caplog):
    body = event()
    body["cycles"][0].update(queued_at_green_start=2**31, remaining_at_green_end=2**31 - 1)
    assert_rejected(queue_handler, caplog, body, "queued_at_green_start")
