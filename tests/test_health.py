import asyncio
from threading import Event
from unittest.mock import MagicMock, Mock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.exc import OperationalError

from lms.agent import main as agent
from lms.core.config import Settings


@pytest.fixture
def healthy_dependencies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TUTOR_MEMORY_ENABLED", "false")
    redis = MagicMock()
    redis.ping.return_value = True
    monkeypatch.setattr(agent, "get_engine", MagicMock())
    monkeypatch.setattr(agent, "get_redis", lambda: redis)


def test_warmup_disabled(monkeypatch: pytest.MonkeyPatch, healthy_dependencies) -> None:
    monkeypatch.setenv("RAG_WARMUP", "false")
    monkeypatch.setattr(agent, "get_settings", Settings)
    warmup = Mock()
    monkeypatch.setattr(agent, "warmup_models", warmup)

    with TestClient(agent.app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["rag_warmup"] == "disabled"
    warmup.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", [False, True])
async def test_warmup_health_transitions(
    monkeypatch: pytest.MonkeyPatch,
    healthy_dependencies,
    caplog: pytest.LogCaptureFixture,
    fails: bool,
) -> None:
    monkeypatch.setenv("RAG_WARMUP", "true")
    monkeypatch.setattr(agent, "get_settings", Settings)
    loop = asyncio.get_running_loop()
    started, finished = asyncio.Event(), asyncio.Event()
    release = Event()

    def run_models() -> None:
        loop.call_soon_threadsafe(started.set)
        assert release.wait(timeout=10)
        if fails:
            raise RuntimeError("sensitive error detail")

    warmup = Mock(side_effect=run_models)
    monkeypatch.setattr(agent, "warmup_models", warmup)
    run_warmup = agent._warmup_rag

    async def observe_warmup(app: FastAPI) -> None:
        await run_warmup(app)
        finished.set()

    monkeypatch.setattr(agent, "_warmup_rag", observe_warmup)
    async with (
        agent.app.router.lifespan_context(agent.app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=agent.app), base_url="http://test"
        ) as client,
    ):
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            response = await client.get("/health")
            assert response.status_code == 503
            assert response.json() == {"status": "starting", "rag_warmup": "running"}
        finally:
            release.set()

        await asyncio.wait_for(finished.wait(), timeout=5)
        response = await client.get("/health")

    warmup.assert_called_once_with()
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "db": "ok",
        "redis": "ok",
        "rag_warmup": "failed" if fails else "ready",
    }
    assert ("rag_warmup_failed type=RuntimeError" in caplog.text) is fails
    assert "sensitive error detail" not in caplog.text


@pytest.mark.parametrize(
    ("db_status", "redis_status", "redis_raises"),
    [("error", "ok", False), ("ok", "error", True), ("error", "error", False)],
)
def test_unhealthy_dependencies(
    monkeypatch: pytest.MonkeyPatch,
    db_status: str,
    redis_status: str,
    redis_raises: bool,
) -> None:
    engine = MagicMock()
    if db_status == "error":
        engine.connect.side_effect = OperationalError(None, None, OSError())
    redis = MagicMock()
    redis.ping.return_value = redis_status == "ok"
    if redis_raises:
        redis.ping.side_effect = RedisConnectionError()
    monkeypatch.setattr(agent, "get_engine", lambda: engine)
    monkeypatch.setattr(agent, "get_redis", lambda: redis)

    with TestClient(agent.app) as client:
        response = client.get("/health")

    assert response.status_code == 503
    assert response.json() == {
        "status": "error",
        "db": db_status,
        "redis": redis_status,
        "rag_warmup": "disabled",
    }
    redis.ping.assert_called_once_with()
