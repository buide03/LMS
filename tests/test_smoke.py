from importlib.metadata import distribution
from os import getenv
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

import lms
from lms.agent import main as agent


def test_package_imports() -> None:
    assert lms.__name__ == "lms"


def test_health(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = MagicMock()
    redis = MagicMock()
    redis.ping.return_value = True
    monkeypatch.setattr(agent, "get_engine", lambda: engine)
    monkeypatch.setattr(agent, "get_redis", lambda: redis)

    with TestClient(agent.app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "db": "ok",
        "redis": "ok",
        "rag_warmup": "disabled",
    }
    connection = engine.connect.return_value.__enter__.return_value
    assert str(connection.execute.call_args.args[0]) == "SELECT 1"
    redis.ping.assert_called_once_with()


def test_analytics_entry_point() -> None:
    entry_points = distribution("lms").entry_points
    (entry_point,) = entry_points.select(group="console_scripts", name="lms-analytics")

    main = entry_point.load()
    assert callable(main)
    from lms.agent.analytics.cli import app

    result = CliRunner().invoke(app, ["--help"], color=False)
    assert result.exit_code == 0
    assert all(name in result.stdout for name in ("run", "resume", "status", "student"))


@pytest.mark.live
def test_live_marker_is_excluded_from_ci() -> None:
    assert getenv("GITHUB_ACTIONS") != "true", "CI must deselect live tests"
