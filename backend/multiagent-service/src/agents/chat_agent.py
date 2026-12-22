"""
DeepSeek chat agent for multiagent-service.

Uses the OpenAI-compatible DeepSeek API so `chat.request` messages can be
answered naturally and, when the user expresses a routing intent, the
routing tool (`plan_route`) is invoked automatically. The model only names the
two places; their coordinates come from the geocoder. The agent returns the
captured `plan_route` payload alongside its natural-language reply so the
caller can deliver both via `chat.response`.

Falls back to a stub reply when `DEEPSEEK_API_KEY` is missing — the service
must still start up cleanly without an API key. Costs: at `max_tokens=500`
on `deepseek-v4-flash`, a typical demo turn is ≪ US$0.001; we additionally
cap each turn at `max_tool_loops` LLM round-trips to keep wild loops from
running up the bill.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import TYPE_CHECKING, Any

from openai import AsyncOpenAI

from src.agents.geocoding import geocode_location
from src.mcp_servers.routing_tool import plan_route
from src.road_rules.manifest import DEFAULT_BBOX

if TYPE_CHECKING:
    from src.agents.chat_history import ChatHistoryStore

logger = logging.getLogger(__name__)

DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
DEFAULT_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-v4-flash")
DEFAULT_TIMEOUT_SECONDS = float(os.getenv("DEEPSEEK_TIMEOUT_SECONDS", "30"))
DEFAULT_MAX_TOKENS = int(os.getenv("DEEPSEEK_MAX_TOKENS", "500"))
DEFAULT_MAX_TOOL_LOOPS = int(os.getenv("DEEPSEEK_MAX_TOOL_LOOPS", "3"))


SYSTEM_INSTRUCTION = (
    "你是一個台北智慧交通助手。當使用者表達路線規劃意圖（例如「從 A 到 B」、"
    "「怎麼去 X」），你必須呼叫 `plan_route` 工具，在 origin 與 destination 填入"
    "地名或地址，系統會查出座標。簡稱請改成正式名稱（例如「北車」改成「台北車站」）。"
    "只有使用者直接給座標時才填「緯度,經度」，絕對不要自己推估座標。"
    "使用者沒說起點或終點時，先詢問，不要呼叫工具。"
    "拿到工具回傳後，用一兩句話總結（路線數、第一條的距離與預估時間）；"
    "endpoint_adjustments 有內容時，說明起點或終點無法直接開車到達，"
    "已改到幾公尺外最近可到達的道路。工具說找不到地點時，"
    "請使用者提供更完整的地名或地址。如果只是閒聊就直接回應，不要呼叫工具。"
)

GENERIC_ERROR_REPLY = "目前服務忙線，請稍後再試。"
FALLBACK_REPLY = "[Multiagent Service] 已收到您的訊息，但 AI 推論功能尚未啟用。"
SERVICE_NOT_READY_REPLY = "服務啟動中，請稍後再試。"
EMPTY_CONTENT_REPLY = "（已收到您的訊息）"
TOOL_LOOP_EXHAUSTED_REPLY = "（已執行工具但回覆超過內部上限）"
PLACEHOLDER_REPLIES = {
    GENERIC_ERROR_REPLY,
    FALLBACK_REPLY,
    SERVICE_NOT_READY_REPLY,
    EMPTY_CONTENT_REPLY,
    TOOL_LOOP_EXHAUSTED_REPLY,
}


# What the model sees. It names places and `_execute_tool` turns them into the
# coordinates that `PlanRouteInput` (src/mcp_servers/routing_tool.py) takes, so
# the model has no coordinate to invent. Keep `top_k` in step with that schema.
PLAN_ROUTE_TOOL = {
    "type": "function",
    "function": {
        "name": "plan_route",
        "description": (
            "Plan up to top_k driving routes between two places in Taipei. "
            "Returns {routes: [...], error: str | null}. Use this whenever "
            "the user wants navigation/route planning."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "origin": {
                    "type": "string",
                    "description": "Origin place name or address, e.g. 台北車站. "
                                   "Use 'latitude,longitude' only if the user typed coordinates.",
                },
                "destination": {
                    "type": "string",
                    "description": "Destination, in the same format as origin",
                },
                "top_k": {
                    "type": "integer",
                    "description": "Number of route alternatives to return (1-10, default 3)",
                    "minimum": 1,
                    "maximum": 10,
                },
            },
            "required": ["origin", "destination"],
        },
    },
}


_ROUTE_SUMMARY_KEYS = ("road_names", "estimated_time_min", "distance_km")


def _summarise_route_result(result: dict[str, Any]) -> dict[str, Any]:
    """What the model needs to describe the routes. Node/edge ids and the
    coordinate/polyline arrays are dropped: they can run to thousands of
    numbers per route and would only inflate token usage. The full payload
    still reaches the client via `route_payload`."""
    moved = [
        {k: a[k] for k in ("endpoint", "distance_m")} for a in result.get("endpoint_adjustments") or []
    ]
    routes = []
    for r in result.get("routes") or []:
        item = {k: r.get(k) for k in _ROUTE_SUMMARY_KEYS if k in r}
        item["speed_camera_count"] = len(r.get("speed_cameras") or [])
        item["parking_suggestion_count"] = len(r.get("parking_suggestions") or [])
        routes.append(item)
    return {"routes": routes, "endpoint_adjustments": moved, "error": result.get("error")}


_COORDINATES = re.compile(r"\s*\(?\s*(-?\d+(?:\.\d+)?)\s*[,，]\s*(-?\d+(?:\.\d+)?)\s*\)?\s*")


async def _locate(place: str) -> tuple[float, float, str] | None:
    """(latitude, longitude, matched name), or None when nothing matches."""
    if given := _COORDINATES.fullmatch(place):
        lat, lng = float(given[1]), float(given[2])
        # A latitude cannot exceed 90, so "121.5,25.0" is unambiguous.
        return (lng, lat, place.strip()) if abs(lat) > 90 else (lat, lng, place.strip())
    found = await geocode_location(place, limit=1, viewbox=os.getenv("BBOX") or DEFAULT_BBOX)
    if not found:
        return None
    return found[0]["latitude"], found[0]["longitude"], found[0]["display_name"].split(",")[0]


class ChatAgent:
    """DeepSeek-backed chat agent with optional routing tool-calling."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = DEFAULT_MODEL,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        max_tool_loops: int = DEFAULT_MAX_TOOL_LOOPS,
        base_url: str = DEEPSEEK_BASE_URL,
        *,
        history_store: "ChatHistoryStore | None" = None,
    ) -> None:
        self._model = model
        self._timeout = timeout_seconds
        self._max_tokens = max_tokens
        self._max_tool_loops = max_tool_loops
        self._history_store = history_store
        if api_key:
            self._client: AsyncOpenAI | None = AsyncOpenAI(api_key=api_key, base_url=base_url)
        else:
            logger.warning("DEEPSEEK_API_KEY not set — chat agent will return fallback stub")
            self._client = None

    @property
    def is_available(self) -> bool:
        return self._client is not None

    async def _execute_tool(self, name: str, args_json: str, captured: dict[str, Any]) -> str:
        """Run a single tool call, mutate `captured`, return the JSON-serialised result for the model."""
        if name != "plan_route":
            return json.dumps({"error": f"unknown tool: {name}"})
        try:
            args = json.loads(args_json or "{}")
        except json.JSONDecodeError as exc:
            return json.dumps({"error": f"invalid tool arguments: {exc}"})
        places = [args.get(k) for k in ("origin", "destination")] if isinstance(args, dict) else []
        if not places or not all(isinstance(p, str) and p.strip() for p in places):
            return json.dumps({"routes": [], "error": "origin and destination must both be place names"})
        try:
            located = []
            for place in places:
                spot = await _locate(place)
                if spot is None:
                    return json.dumps(
                        {"routes": [], "error": f"在台北範圍內找不到「{place.strip()}」"}, ensure_ascii=False,
                    )
                located.append(spot)
            (o_lat, o_lng, origin), (d_lat, d_lng, destination) = located
            result = await plan_route(
                origin_lat=o_lat, origin_lng=o_lng, dest_lat=d_lat, dest_lng=d_lng,
                **({"top_k": args["top_k"]} if "top_k" in args else {}),
            )
        except Exception as exc:
            logger.exception("plan_route tool execution failed: %s", exc)
            return json.dumps({"routes": [], "error": "internal error"})
        if not result.get("error"):
            # chat.response.route_payload is a single object, so a second
            # successful call within the same turn overwrites the first —
            # warn so this is visible in logs if it ever happens.
            if captured["payload"] is not None:
                logger.warning(
                    "plan_route called multiple times in one chat turn — "
                    "previous payload (%d routes) will be overwritten",
                    len((captured["payload"].get("routes") or [])),
                )
            captured["payload"] = result
        summary = _summarise_route_result(result)
        summary["matched_places"] = {"origin": origin, "destination": destination}
        return json.dumps(summary, ensure_ascii=False)

    def _should_append_reply(self, reply: str) -> bool:
        return bool(reply) and reply not in PLACEHOLDER_REPLIES

    async def _append_history_if_needed(self, session_id: str | None, content: str, reply: str) -> None:
        if not session_id or self._history_store is None or not self._should_append_reply(reply):
            return
        try:
            await self._history_store.append_turn(session_id, content, reply)
        except Exception:
            logger.warning("append_turn failed", exc_info=True)

    async def agenerate(self, content: str, session_id: str | None = None) -> dict[str, Any]:
        """Generate a reply (and optional route payload) for a chat message.

        Returns:
            `{"reply": str, "route_payload": dict | None}`.
        """
        if self._client is None:
            return {"reply": FALLBACK_REPLY, "route_payload": None}

        # Refuse to call the model with no graph wired up — the routing tool
        # would always return "service not ready".
        from src.kafka import runtime as kafka_runtime

        if kafka_runtime.get_graph() is None or kafka_runtime.get_session_factory() is None:
            logger.warning("Chat agent invoked before runtime ready — returning service-not-ready reply")
            return {"reply": SERVICE_NOT_READY_REPLY, "route_payload": None}

        captured: dict[str, Any] = {"payload": None}
        history: list[dict[str, Any]] = []
        if session_id and self._history_store:
            history = await self._history_store.load(session_id)
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_INSTRUCTION},
            *history,
            {"role": "user", "content": content},
        ]

        try:
            for _ in range(self._max_tool_loops):
                response = await asyncio.wait_for(
                    self._client.chat.completions.create(
                        model=self._model,
                        messages=messages,
                        tools=[PLAN_ROUTE_TOOL],
                        tool_choice="auto",
                        max_tokens=self._max_tokens,
                        stream=False,
                        # Disable DeepSeek thinking mode — saves output tokens
                        # and avoids needing to round-trip `reasoning_content`.
                        extra_body={"thinking": {"type": "disabled"}},
                    ),
                    timeout=self._timeout,
                )
                choice_msg = response.choices[0].message
                # Keep the in-flight tool loop coherent. Redis history is only
                # appended once a final assistant text reply is known.
                assistant_entry: dict[str, Any] = {
                    "role": "assistant",
                    "content": choice_msg.content or "",
                }
                if choice_msg.tool_calls:
                    assistant_entry["tool_calls"] = [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                        }
                        for tc in choice_msg.tool_calls
                    ]
                messages.append(assistant_entry)

                if not choice_msg.tool_calls:
                    reply = (choice_msg.content or "").strip() or EMPTY_CONTENT_REPLY
                    await self._append_history_if_needed(session_id, content, reply)
                    return {"reply": reply, "route_payload": captured["payload"]}

                # Run every requested tool call and feed results back as `tool` messages.
                for tc in choice_msg.tool_calls:
                    tool_output = await self._execute_tool(tc.function.name, tc.function.arguments, captured)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": tool_output,
                        }
                    )
            # Loop exhausted without a final assistant text reply.
            logger.warning("Chat agent hit max_tool_loops=%d", self._max_tool_loops)
            reply = TOOL_LOOP_EXHAUSTED_REPLY
            await self._append_history_if_needed(session_id, content, reply)
            return {
                "reply": reply,
                "route_payload": captured["payload"],
            }
        except asyncio.TimeoutError:
            logger.error("DeepSeek agent timed out after %.1fs", self._timeout)
            return {"reply": GENERIC_ERROR_REPLY, "route_payload": None}
        except Exception as exc:
            logger.exception("DeepSeek agent call failed: %s", exc)
            return {"reply": GENERIC_ERROR_REPLY, "route_payload": None}


def build_chat_agent_from_env() -> ChatAgent:
    """Construct a ChatAgent honoring `DEEPSEEK_API_KEY` from env."""
    from src.agents.chat_history import build_chat_history_store_from_env

    return ChatAgent(
        api_key=os.getenv("DEEPSEEK_API_KEY"),
        history_store=build_chat_history_store_from_env(),
    )
