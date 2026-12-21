"""Unit tests for the FastAPI application endpoints."""
import asyncio

import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from httpx import AsyncClient, ASGITransport

import main
from main import app
from src.agents.queue_overlay import QueueAwareWeightProvider


@pytest.fixture(autouse=True)
def _mock_lifespan_deps():
    """Mock external dependencies triggered by the app lifespan."""
    with (
        patch("main.seed_speed_cameras", new_callable=AsyncMock),
        patch("main.seed_parking_lots", new_callable=AsyncMock),
        patch("main.RoadGraph.from_db", new_callable=AsyncMock),
        patch("main.start_kafka_consumer", new_callable=AsyncMock),
        patch("main.run_periodic_vd_refresh", new_callable=AsyncMock),
        patch("main.run_periodic_queue_expiry", new_callable=AsyncMock),
        patch("main.run_periodic_parking_refresh", new_callable=AsyncMock),
        patch("main.TaipeiWeightProvider"),
    ):
        yield


@pytest.mark.asyncio
@pytest.mark.parametrize("exceptional", [False, True])
async def test_lifespan_shares_one_provider_and_awaits_shutdown(monkeypatch, exceptional):
    seed_session = MagicMock()
    seed_session.execute = AsyncMock(return_value=MagicMock())

    async def sessions():
        yield seed_session

    factory = MagicMock()
    graph = main.RoadGraph.from_db.return_value
    inner = main.TaipeiWeightProvider.return_value
    inner.rebuild = AsyncMock()
    workers = []

    async def until_cancelled(*_):
        workers.append(asyncio.current_task())
        await asyncio.Event().wait()

    for worker in (main.start_kafka_consumer, main.run_periodic_parking_refresh,
                   main.run_periodic_vd_refresh, main.run_periodic_queue_expiry):
        worker.side_effect = until_cancelled
    monkeypatch.setattr(main, "get_session", sessions)
    monkeypatch.setattr(main, "async_session", factory)
    monkeypatch.setattr(main, "build_chat_agent_from_env", lambda: None)
    with patch.object(main, "kafka_runtime") as runtime:
        try:
            async with main.lifespan(app):
                await asyncio.sleep(0)
                inner.rebuild.assert_awaited_once_with(factory)
                inner.apply_to_graph.assert_called_once_with(graph)
                overlay = runtime.set_weight_provider.call_args.args[0]
                assert isinstance(overlay, QueueAwareWeightProvider)
                assert overlay.inner is inner and overlay.graph is graph
                assert runtime.set_runtime.call_args.kwargs["graph"] is graph
                main.run_periodic_vd_refresh.assert_awaited_once_with(graph, overlay, factory)
                main.run_periodic_queue_expiry.assert_awaited_once_with(overlay)
                assert len(workers) == 4
                if exceptional:
                    raise RuntimeError("lifespan interrupted")
        except RuntimeError as exc:
            assert exceptional and str(exc) == "lifespan interrupted"
    assert all(task.cancelled() for task in workers)


def _ready_consumer():
    return {"running": True, "topics": ["route.request"], "ready": True,
            "assigned_partitions": ["route.request[0]"], "restarts": 0, "last_error": None}


def _graph_with_nodes():
    from unittest.mock import MagicMock
    g = MagicMock()
    g.nodes = {1: object()}
    return g


@pytest.mark.asyncio
async def test_health_endpoint_returns_healthy_when_ready():
    """GET /health returns 200 healthy once graph + consumer assignment are ready."""
    transport = ASGITransport(app=app)
    with patch("main.consumer_status", return_value=_ready_consumer()), \
         patch("main.kafka_runtime.get_graph", return_value=_graph_with_nodes()):
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert data["service"] == "multiagent-service"
    # Data-source health is reported but does not gate readiness.
    assert set(data["data"]) == {"parking", "speed_cameras"}
    assert "fresh" in data["data"]["parking"]
    assert "min_expected" in data["data"]["speed_cameras"]


@pytest.mark.asyncio
async def test_health_endpoint_503_until_consumer_has_partitions():
    """Cold start: graph loaded but partitions not yet assigned -> 503."""
    not_ready = {**_ready_consumer(), "ready": False, "assigned_partitions": []}
    transport = ASGITransport(app=app)
    with patch("main.consumer_status", return_value=not_ready), \
         patch("main.kafka_runtime.get_graph", return_value=_graph_with_nodes()):
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health")

    assert response.status_code == 503
    assert response.json()["checks"] == {"road_graph": True, "kafka_consumer": False}


@pytest.mark.asyncio
async def test_health_endpoint_503_without_graph():
    transport = ASGITransport(app=app)
    with patch("main.consumer_status", return_value=_ready_consumer()), \
         patch("main.kafka_runtime.get_graph", return_value=None):
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health")

    assert response.status_code == 503
    assert response.json()["checks"]["road_graph"] is False


@pytest.mark.asyncio
async def test_liveness_endpoint_always_ok():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health/live")
    assert response.status_code == 200
    assert response.json()["status"] == "alive"


@pytest.mark.asyncio
async def test_health_endpoint_returns_json():
    """GET /health should return JSON content type."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health")

    assert "application/json" in response.headers["content-type"]


@pytest.mark.asyncio
async def test_nonexistent_route_returns_404():
    """GET /nonexistent should return 404."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/nonexistent")

    assert response.status_code == 404
