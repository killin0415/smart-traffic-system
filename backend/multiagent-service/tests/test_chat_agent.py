"""Tests for the DeepSeek-backed ChatAgent: tool-call path, chitchat, fallback, and timeout."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from fakeredis.aioredis import FakeRedis

from src.agents.chat_agent import (
    FALLBACK_REPLY,
    GENERIC_ERROR_REPLY,
    PLAN_ROUTE_TOOL,
    SERVICE_NOT_READY_REPLY,
    SYSTEM_INSTRUCTION,
    ChatAgent,
)
from src.agents.chat_history import ChatHistoryStore
from src.kafka import runtime as kafka_runtime


@pytest.fixture
def _wired_runtime():
    """Wire kafka_runtime so ChatAgent thinks the service is ready."""

    class _FakeSessionCtx:
        async def __aenter__(self):
            return MagicMock()

        async def __aexit__(self, exc_type, exc, tb):
            return False

    fake_factory = lambda: _FakeSessionCtx()
    kafka_runtime.set_runtime(graph=MagicMock(), loop=MagicMock(), session_factory=fake_factory)
    yield
    kafka_runtime.set_runtime(graph=None, loop=None, session_factory=None)


def _make_response(*, content: str | None = None, tool_calls: list[tuple[str, str, str]] | None = None):
    """Construct a fake OpenAI ChatCompletion response object.

    `tool_calls` is a list of `(id, name, arguments_json)` tuples.
    """
    msg = SimpleNamespace(content=content, tool_calls=None)
    if tool_calls:
        msg.tool_calls = [
            SimpleNamespace(
                id=tcid,
                type="function",
                function=SimpleNamespace(name=name, arguments=args_json),
            )
            for tcid, name, args_json in tool_calls
        ]
    choice = SimpleNamespace(message=msg, index=0, finish_reason="stop")
    return SimpleNamespace(choices=[choice])


@pytest_asyncio.fixture
async def redis_client():
    client = FakeRedis(decode_responses=True)
    try:
        yield client
    finally:
        await client.aclose()


def _make_agent_with_mock_client(create_side_effect, *, history_store=None):
    """Build a ChatAgent whose client.chat.completions.create is mocked."""
    agent = ChatAgent(api_key="dummy-key", history_store=history_store)
    fake_client = MagicMock()
    fake_client.chat = MagicMock()
    fake_client.chat.completions = MagicMock()
    fake_client.chat.completions.create = AsyncMock(side_effect=create_side_effect)
    agent._client = fake_client
    return agent, fake_client


# ---------- 1. Fallback when no API key ----------


@pytest.mark.asyncio
async def test_fallback_when_api_key_missing():
    """No API key → log warning, return stub reply, route_payload=None."""
    agent = ChatAgent(api_key=None)
    out = await agent.agenerate("我從台北車站想去信義誠品")
    assert out == {"reply": FALLBACK_REPLY, "route_payload": None}


# ---------- 2. Service not ready ----------


@pytest.mark.asyncio
async def test_service_not_ready_when_runtime_unwired():
    kafka_runtime.set_runtime(graph=None, loop=None, session_factory=None)
    agent = ChatAgent(api_key="dummy-key")
    agent._client = MagicMock()  # would otherwise fall back
    out = await agent.agenerate("hi")
    assert out == {"reply": SERVICE_NOT_READY_REPLY, "route_payload": None}


# ---------- 3. Chitchat (no tool call) ----------


@pytest.mark.asyncio
async def test_chitchat_returns_reply_only(_wired_runtime):
    async def fake_create(**kwargs):
        return _make_response(content="你好！有什麼可以幫忙的嗎？")

    agent, _ = _make_agent_with_mock_client(fake_create)
    out = await agent.agenerate("你好")
    assert out["reply"] == "你好！有什麼可以幫忙的嗎？"
    assert out["route_payload"] is None


# ---------- 4. Route intent triggers tool, payload captured ----------


@pytest.mark.asyncio
async def test_route_intent_invokes_tool_and_captures_payload(_wired_runtime, monkeypatch):
    """Multi-turn loop: model asks for tool → we execute → model finishes."""
    fake_route_result = {
        "routes": [
            {
                "path": [1, 2, 3],
                "edges": [10, 20],
                "road_names": ["市民大道", "忠孝東路"],
                "estimated_time_min": 12.5,
                "distance_km": 4.2,
                "speed_cameras": [],
                "coordinates": [[25.0, 121.5]],
                "queue_delay_min": 1.75,
                "time_breakdown": {
                    "driving_seconds": 625, "signal_count": 1, "signal_seconds": 20, "queue_seconds": 105,
                },
                "queue_cameras": [{
                    "camera_id": "T000262", "traffic_level": "heavy", "cycles": [{"uncleared": True}],
                }],
            }
        ],
        "queue_baseline": {"rerouted": True, "queue_cameras": [{"camera_id": "T000262"}]},
        "endpoint_adjustments": [
            {"endpoint": "destination", "latitude": 25.0, "longitude": 121.5, "distance_m": 378},
        ],
        "error": None,
    }

    call_count = {"n": 0}

    async def fake_create(**kwargs):
        call_count["n"] += 1
        if call_count["n"] == 1:
            # First turn: model issues a tool call.
            return _make_response(
                content=None,
                tool_calls=[
                    (
                        "call_1",
                        "plan_route",
                        json.dumps({"origin": "台北車站", "destination": "信義誠品", "top_k": 3}),
                    )
                ],
            )
        # Second turn: model responds with final summary.
        tool = next(m for m in kwargs["messages"] if m["role"] == "tool")
        assert json.loads(tool["content"]) == {"error": None, "matched_places": {
            "origin": "臺北車站", "destination": "誠品信義店",
        }, "endpoint_adjustments": [{"endpoint": "destination", "distance_m": 378}], "routes": [{
            "road_names": ["市民大道", "忠孝東路"], "estimated_time_min": 12.5,
            "distance_km": 4.2, "speed_camera_count": 0, "parking_suggestion_count": 0,
        }]}
        return _make_response(content="已為您規劃 1 條路線，預估 12.5 分鐘。")

    found = {
        "台北車站": [{"latitude": 25.0462, "longitude": 121.5175, "display_name": "臺北車站, 49, 忠孝西路一段"},
                 {"latitude": 25.0487, "longitude": 121.5143, "display_name": "台北車站, 鄭州路"}],
        "信義誠品": [{"latitude": 25.0397, "longitude": 121.5655, "display_name": "誠品信義店, 松高路"}],
    }
    geocode = AsyncMock(side_effect=lambda query, **_: found[query])
    monkeypatch.setenv("BBOX", "121.4,24.9,121.7,25.3")
    with patch("src.agents.chat_agent.geocode_location", geocode), patch(
        "src.agents.chat_agent.plan_route", new=AsyncMock(return_value=fake_route_result)
    ) as mock_plan_route:
        agent, _ = _make_agent_with_mock_client(fake_create)
        out = await agent.agenerate("我從台北車站想去信義誠品")

    assert out["reply"] == "已為您規劃 1 條路線，預估 12.5 分鐘。"
    assert out["route_payload"] == fake_route_result
    mock_plan_route.assert_awaited_once_with(
        origin_lat=25.0462, origin_lng=121.5175, dest_lat=25.0397, dest_lng=121.5655, top_k=3,
    )
    assert [c.kwargs for c in geocode.await_args_list] == [
        {"limit": 1, "viewbox": "121.4,24.9,121.7,25.3"},
    ] * 2
    # Should make exactly two LLM calls (tool turn + reply turn).
    assert call_count["n"] == 2


# ---------- 5. Tool returns error → no payload captured ----------


@pytest.mark.asyncio
async def test_tool_error_result_not_captured(_wired_runtime):
    call_count = {"n": 0}

    async def fake_create(**kwargs):
        call_count["n"] += 1
        if call_count["n"] == 1:
            return _make_response(
                tool_calls=[
                    (
                        "call_1",
                        "plan_route",
                        json.dumps({"origin": "25.0,121.5", "destination": "25.1,121.6"}),
                    )
                ],
            )
        return _make_response(content="抱歉，找不到路線。")

    with patch(
        "src.agents.chat_agent.plan_route",
        new=AsyncMock(return_value={"routes": [], "error": "no path found between origin and destination"}),
    ):
        agent, _ = _make_agent_with_mock_client(fake_create)
        out = await agent.agenerate("我想從一個怪地方去另一個怪地方")

    assert out["reply"] == "抱歉，找不到路線。"
    assert out["route_payload"] is None


# ---------- 6. Timeout ----------


@pytest.mark.asyncio
async def test_timeout_returns_generic_error(_wired_runtime):
    async def hanging_create(**kwargs):
        await asyncio.sleep(10)  # never returns within timeout
        return _make_response(content="should never get here")

    agent, _ = _make_agent_with_mock_client(hanging_create)
    agent._timeout = 0.05  # tiny timeout for fast test
    out = await agent.agenerate("你好")
    assert out == {"reply": GENERIC_ERROR_REPLY, "route_payload": None}


# ---------- 7. API error ----------


@pytest.mark.asyncio
async def test_api_error_returns_generic_error(_wired_runtime):
    async def boom(**kwargs):
        raise RuntimeError("API outage")

    agent, _ = _make_agent_with_mock_client(boom)
    out = await agent.agenerate("你好")
    assert out == {"reply": GENERIC_ERROR_REPLY, "route_payload": None}


# ---------- 8. Tool-loop limit guard ----------


@pytest.mark.asyncio
async def test_max_tool_loops_guard(_wired_runtime):
    """If the model keeps requesting tool calls, the agent caps total LLM rounds."""

    async def always_tool(**kwargs):
        return _make_response(
            tool_calls=[
                (
                    "call_x",
                    "plan_route",
                    json.dumps({"origin": "25.0,121.5", "destination": "25.1,121.6"}),
                )
            ],
        )

    with patch(
        "src.agents.chat_agent.plan_route",
        new=AsyncMock(return_value={"routes": [{"path": [1], "edges": [], "road_names": [], "estimated_time_min": 0, "distance_km": 0, "speed_cameras": []}], "error": None}),
    ) as mock_plan:
        agent, fake_client = _make_agent_with_mock_client(always_tool)
        agent._max_tool_loops = 2
        out = await agent.agenerate("loop please")

    # Loop exhausted: agent returns its overflow message but still surfaces last captured payload.
    assert "上限" in out["reply"]
    assert out["route_payload"] is not None
    # Exactly max_tool_loops LLM calls were made.
    assert fake_client.chat.completions.create.await_count == 2
    # Tool was executed each round.
    assert mock_plan.await_count == 2


# ---------- 9. Chat history integration ----------


@pytest.mark.asyncio
async def test_session_history_is_prepended_between_system_and_current_user(_wired_runtime, redis_client):
    store = ChatHistoryStore(redis_client, max_turns=3, ttl_seconds=60)
    await store.append_turn("s-history", "上一輪 user", "上一輪 assistant")
    captured_messages = []

    async def fake_create(**kwargs):
        captured_messages.append([message.copy() for message in kwargs["messages"]])
        return _make_response(content="本輪回答")

    agent, _ = _make_agent_with_mock_client(fake_create, history_store=store)

    await agent.agenerate("本輪 user", session_id="s-history")

    messages = captured_messages[0]
    assert messages == [
        {"role": "system", "content": messages[0]["content"]},
        {"role": "user", "content": "上一輪 user"},
        {"role": "assistant", "content": "上一輪 assistant"},
        {"role": "user", "content": "本輪 user"},
    ]


@pytest.mark.asyncio
async def test_missing_session_id_keeps_stateless_messages_and_does_not_write_redis(_wired_runtime, redis_client):
    store = ChatHistoryStore(redis_client, max_turns=3, ttl_seconds=60)
    captured_messages = []

    async def fake_create(**kwargs):
        captured_messages.append([message.copy() for message in kwargs["messages"]])
        return _make_response(content="stateless reply")

    agent, _ = _make_agent_with_mock_client(fake_create, history_store=store)

    await agent.agenerate("你好")

    messages = captured_messages[0]
    assert [message["role"] for message in messages] == ["system", "user"]
    assert messages[-1]["content"] == "你好"
    assert await redis_client.keys("chat:history:*") == []


@pytest.mark.asyncio
async def test_history_store_none_with_session_id_keeps_stateless_messages(_wired_runtime):
    captured_messages = []

    async def fake_create(**kwargs):
        captured_messages.append([message.copy() for message in kwargs["messages"]])
        return _make_response(content="stateless reply")

    agent, _ = _make_agent_with_mock_client(fake_create, history_store=None)

    await agent.agenerate("你好", session_id="s-no-store")

    messages = captured_messages[0]
    assert [message["role"] for message in messages] == ["system", "user"]
    assert messages[-1]["content"] == "你好"


@pytest.mark.asyncio
async def test_successful_tool_call_turn_appends_only_user_and_final_assistant_text(_wired_runtime, redis_client):
    store = ChatHistoryStore(redis_client, max_turns=5, ttl_seconds=60)
    call_count = {"n": 0}

    async def fake_create(**kwargs):
        call_count["n"] += 1
        if call_count["n"] == 1:
            return _make_response(
                tool_calls=[
                    (
                        "call_1",
                        "plan_route",
                        json.dumps({"origin": "25.0478,121.5170", "destination": "25.0418,121.5654"}),
                    )
                ],
            )
        return _make_response(content="已為您規劃路線。")

    with patch(
        "src.agents.chat_agent.plan_route",
        new=AsyncMock(return_value={"routes": [{"path": [1], "edges": []}], "error": None}),
    ):
        agent, _ = _make_agent_with_mock_client(fake_create, history_store=store)
        await agent.agenerate("幫我規劃路線", session_id="s-tool")

    entries = await store.load("s-tool")
    assert entries == [
        {"role": "user", "content": "幫我規劃路線"},
        {"role": "assistant", "content": "已為您規劃路線。"},
    ]
    assert all("tool_calls" not in entry for entry in entries)
    assert await redis_client.llen("chat:history:s-tool") == 2


@pytest.mark.asyncio
async def test_timeout_reply_does_not_append_history(_wired_runtime, redis_client):
    store = ChatHistoryStore(redis_client, max_turns=3, ttl_seconds=60)
    await store.append_turn("s-timeout", "before user", "before assistant")

    async def hanging_create(**kwargs):
        await asyncio.sleep(10)
        return _make_response(content="should never get here")

    agent, _ = _make_agent_with_mock_client(hanging_create, history_store=store)
    agent._timeout = 0.05

    out = await agent.agenerate("會 timeout", session_id="s-timeout")

    assert out == {"reply": GENERIC_ERROR_REPLY, "route_payload": None}
    assert await store.load("s-timeout") == [
        {"role": "user", "content": "before user"},
        {"role": "assistant", "content": "before assistant"},
    ]


@pytest.mark.asyncio
async def test_history_trims_oldest_turn_after_max_turns_plus_one(_wired_runtime, redis_client):
    max_turns = 2
    store = ChatHistoryStore(redis_client, max_turns=max_turns, ttl_seconds=60)

    async def fake_create(**kwargs):
        user_content = kwargs["messages"][-1]["content"]
        return _make_response(content=f"reply to {user_content}")

    agent, _ = _make_agent_with_mock_client(fake_create, history_store=store)

    for idx in range(max_turns + 1):
        await agent.agenerate(f"user-{idx}", session_id="s-trim")

    assert await redis_client.llen("chat:history:s-trim") == max_turns * 2
    assert await store.load("s-trim") == [
        {"role": "user", "content": "user-1"},
        {"role": "assistant", "content": "reply to user-1"},
        {"role": "user", "content": "user-2"},
        {"role": "assistant", "content": "reply to user-2"},
    ]


@pytest.mark.asyncio
async def test_tool_failure_does_not_send_details_to_the_model(caplog):
    agent = ChatAgent(api_key="test-key")
    with patch(
        "src.agents.chat_agent.plan_route",
        AsyncMock(side_effect=RuntimeError("SELECT secret FROM speed_camera")),
    ):
        out = await agent._execute_tool(
            "plan_route", '{"origin": "25.0,121.5", "destination": "25.1,121.6"}', {"payload": None},
        )
    assert json.loads(out) == {"routes": [], "error": "internal error"}
    assert "SELECT secret FROM speed_camera" in caplog.text


# ---------- 10. Places are looked up, never guessed ----------


def test_the_model_is_never_asked_for_or_offered_coordinates_to_guess():
    parameters = PLAN_ROUTE_TOOL["function"]["parameters"]
    assert set(parameters["properties"]) == {"origin", "destination", "top_k"}
    assert parameters["required"] == ["origin", "destination"]
    assert "自行推估台北市區內地點的座標" not in SYSTEM_INSTRUCTION


async def _run_tool(args, geocode, result=None):
    plan = AsyncMock(return_value=result or {"routes": [{"path": [1]}], "error": None})
    captured = {"payload": None}
    with patch("src.agents.chat_agent.geocode_location", geocode), patch(
        "src.agents.chat_agent.plan_route", plan
    ):
        out = await ChatAgent(api_key="k")._execute_tool("plan_route", json.dumps(args), captured)
    return json.loads(out), plan, captured["payload"]


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["25.0665,121.5549", " (25.0665, 121.5549) ", "25.0665，121.5549", "121.5549,25.0665"])
async def test_coordinates_from_the_user_are_used_as_given(text):
    geocode = AsyncMock()
    out, plan, _ = await _run_tool({"origin": text, "destination": "25.04,121.51"}, geocode)
    geocode.assert_not_awaited()
    assert plan.await_args.kwargs == {
        "origin_lat": 25.0665, "origin_lng": 121.5549, "dest_lat": 25.04, "dest_lng": 121.51,
    }
    assert out["error"] is None


@pytest.mark.asyncio
async def test_an_unknown_place_is_reported_by_name_and_never_routed():
    async def geocode(query, **_):
        return [] if query == "不存在的地方" else [{"latitude": 25.0, "longitude": 121.5, "display_name": "x"}]

    out, plan, payload = await _run_tool({"origin": "台北車站", "destination": "不存在的地方"}, geocode)
    plan.assert_not_awaited()
    assert payload is None and out["routes"] == []
    assert "不存在的地方" in out["error"] and "台北車站" not in out["error"]


@pytest.mark.asyncio
@pytest.mark.parametrize("args", [
    {}, {"origin": "台北車站"}, {"origin": "台北車站", "destination": "  "}, {"origin": 25.0, "destination": "台北101"},
    ["台北車站", "台北101"],
])
async def test_missing_places_are_rejected_before_any_lookup(args):
    geocode = AsyncMock()
    out, plan, _ = await _run_tool(args, geocode)
    geocode.assert_not_awaited()
    plan.assert_not_awaited()
    assert "origin" in out["error"] and "destination" in out["error"]
