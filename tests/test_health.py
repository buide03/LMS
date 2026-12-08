from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.exc import OperationalError

from lms.agent import main as agent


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
    }
    redis.ping.assert_called_once_with()
