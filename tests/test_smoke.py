from importlib.metadata import distribution
from os import getenv
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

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


def test_analytics_placeholder(capsys: pytest.CaptureFixture[str]) -> None:
    entry_points = distribution("lms").entry_points
    (entry_point,) = entry_points.select(group="console_scripts", name="lms-analytics")

    with pytest.raises(SystemExit) as error:
        entry_point.load()()

    assert error.value.code == 2
    assert capsys.readouterr().out == "not implemented\n"


@pytest.mark.live
def test_live_marker_is_excluded_from_ci() -> None:
    assert getenv("GITHUB_ACTIONS") != "true", "CI must deselect live tests"
