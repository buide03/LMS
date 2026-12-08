from importlib.metadata import distribution
from os import getenv

import pytest
from fastapi.testclient import TestClient

import lms
from lms.agent.main import app


def test_package_imports() -> None:
    assert lms.__name__ == "lms"


def test_health() -> None:
    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize("command", ["lms-content", "lms-analytics"])
def test_placeholder_commands(command: str, capsys: pytest.CaptureFixture[str]) -> None:
    entry_points = distribution("lms").entry_points
    (entry_point,) = entry_points.select(group="console_scripts", name=command)

    with pytest.raises(SystemExit) as error:
        entry_point.load()()

    assert error.value.code == 2
    assert capsys.readouterr().out == "not implemented\n"


@pytest.mark.live
def test_live_marker_is_excluded_from_ci() -> None:
    assert getenv("GITHUB_ACTIONS") != "true", "CI must deselect live tests"
