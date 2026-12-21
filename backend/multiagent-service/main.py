"""
Multiagent Service - Main Entry Point
Runs FastAPI (HTTP) + Kafka consumer concurrently.
"""
import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
import uvicorn

_parents = Path(__file__).resolve().parents
_env_path = _parents[2] / ".env" if len(_parents) > 2 else None
if _env_path is not None and _env_path.exists():
    for line in _env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip())

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

from src.agents.chat_agent import build_chat_agent_from_env
from src.agents.parking import parking_source_status, run_periodic_parking_refresh
from src.agents.queue_overlay import QueueAwareWeightProvider, run_periodic_queue_expiry
from src.agents.routing import RoadGraph
from src.agents.vd_traffic import run_periodic_vd_refresh
from src.agents.weight_provider import TaipeiWeightProvider
from src.db import async_session, get_session
from src.db.seed_taipei import seed_parking_lots
from src.db.speed_camera import seed_speed_cameras, speed_camera_status
from src.kafka import runtime as kafka_runtime
from src.kafka.consumer import consumer_status, start_kafka_consumer


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    FastAPI lifespan handler.
    Seeds data, loads the in-memory RoadGraph, and starts the Kafka consumer.
    """
    # --- Startup ---
    print("=" * 50)
    print("[Multiagent Service] Starting up...")
    print("=" * 50)

    # Fail before seeding against stale edge IDs. data-init publishes the
    # graph, VD snaps and turn policy together; never repair one in isolation.
    async with async_session() as session:
        graph = await RoadGraph.from_db(session)

    async for session in get_session():
        await seed_speed_cameras(session)
        await seed_parking_lots(session)

    # Build initial dynamic weights from latest VD readings.
    weight_provider = QueueAwareWeightProvider(TaipeiWeightProvider(), graph)
    await weight_provider.rebuild(async_session)
    weight_provider.apply_to_graph(graph)

    # Build chat agent (graceful no-op when LLM API key missing).
    chat_agent = build_chat_agent_from_env()

    # Share runtime with Kafka consumer thread.
    kafka_runtime.set_runtime(
        graph=graph,
        loop=asyncio.get_running_loop(),
        session_factory=async_session,
        chat_agent=chat_agent,
    )
    kafka_runtime.set_weight_provider(weight_provider)

    tasks = (
        asyncio.create_task(start_kafka_consumer(), name="kafka"),
        asyncio.create_task(
            run_periodic_vd_refresh(graph, weight_provider, async_session), name="vd-refresh"
        ),
        asyncio.create_task(run_periodic_parking_refresh(async_session), name="parking-refresh"),
        asyncio.create_task(run_periodic_queue_expiry(weight_provider), name="queue-expiry"),
    )
    print("[Multiagent Service] All components started successfully!")
    try:
        yield
    finally:
        print("[Multiagent Service] Shutting down...")
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        kafka_runtime.set_weight_provider(None)
        kafka_runtime.set_runtime(graph=None, loop=None, session_factory=None)
        print("[Multiagent Service] Shutdown complete.")


app = FastAPI(
    title="Smart Traffic Multiagent Service",
    description="Multi-Agent AI service for intelligent traffic navigation",
    version="0.1.0",
    lifespan=lifespan,
)


@app.get("/health/live")
async def liveness_check():
    """Liveness: the process is up and serving HTTP."""
    return {"status": "alive", "service": "multiagent-service"}


@app.get("/health")
async def health_check():
    """Readiness: 200 only when requests can actually be answered — the road
    graph is loaded and the Kafka consumer is running with partitions of
    every subscribed topic assigned. 503 otherwise (still starting, or the
    consumer died and is being restarted)."""
    graph = kafka_runtime.get_graph()
    consumer = consumer_status()
    checks = {
        "road_graph": graph is not None and bool(graph.nodes),
        "kafka_consumer": consumer["ready"],
    }
    ready = all(checks.values())
    body = {
        "status": "healthy" if ready else "starting",
        "service": "multiagent-service",
        "checks": checks,
        "kafka": {
            "assigned_partitions": consumer["assigned_partitions"],
            "restarts": consumer["restarts"],
        },
        # Informational: degraded data sources don't block readiness.
        "data": {
            "parking": parking_source_status(),
            "speed_cameras": speed_camera_status(),
        },
    }
    return JSONResponse(status_code=200 if ready else 503, content=body)


if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
    )
