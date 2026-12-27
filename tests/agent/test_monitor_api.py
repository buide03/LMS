"""Check authentication and request validation through the production router."""

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from lms.agent import main, monitor_api, quiz_import, signing
from lms.core.config import Settings, get_settings

SECRET = "monitor-fixture-secret"
MONITOR = "/agent-monitor/summary"


@pytest.fixture
def client(monkeypatch):
    settings = Settings(_env_file=None, aitutor_jwt_secret=SECRET, trace_enabled=False)
    monkeypatch.setitem(main.app.dependency_overrides, get_settings, lambda: settings)
    return TestClient(main.app)


def headers(body, context=signing.MONITOR_SUMMARY):
    return {"X-AITutor-Signature": signing.sign_payload(body, SECRET, context)}


def test_monitor_rejects_missing_wrong_and_cross_endpoint_signatures(client):
    timestamp = int(datetime.now(UTC).timestamp())
    body = json.dumps({"timestamp": timestamp, "days": 7}).encode()
    quiz_body = json.dumps(
        {"timestamp": timestamp, "courseid": 1, "userid": 2}
    ).encode()
    assert client.post(MONITOR, content=body).status_code == 401
    assert (
        client.post(
            MONITOR, content=body, headers={"X-AITutor-Signature": "0" * 64}
        ).status_code
        == 401
    )
    assert (
        client.post(
            MONITOR,
            content=body,
            headers={"X-AITutor-Signature": quiz_import.sign_payload(body, SECRET)},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/quiz/extract", content=quiz_body, headers=headers(quiz_body)
        ).status_code
        == 401
    )


@pytest.mark.parametrize("skew", [-310, 310])
def test_monitor_rejects_stale_or_future_timestamp(client, skew):
    body = json.dumps(
        {"timestamp": int(datetime.now(UTC).timestamp()) + skew, "days": 7}
    ).encode()
    assert client.post(MONITOR, content=body, headers=headers(body)).status_code == 401


@pytest.mark.parametrize("days", [0, 31, "7", False, None])
def test_monitor_validates_days(client, days):
    body = json.dumps(
        {"timestamp": int(datetime.now(UTC).timestamp()), "days": days}
    ).encode()
    assert client.post(MONITOR, content=body, headers=headers(body)).status_code == 422


def test_monitor_rejects_oversize_body(client):
    body = b"x" * 1025
    assert client.post(MONITOR, content=body, headers=headers(body)).status_code == 413


def test_monitor_missing_secret(client, monkeypatch):
    settings = Settings(_env_file=None, aitutor_jwt_secret=None)
    monkeypatch.setitem(main.app.dependency_overrides, get_settings, lambda: settings)
    assert client.post(MONITOR).status_code == 503


def test_monitor_database_failure_returns_generic_status(client, monkeypatch):
    def unavailable():
        raise SQLAlchemyError("private connection details")

    monkeypatch.setattr(monitor_api, "get_session", unavailable)
    body = json.dumps(
        {"timestamp": int(datetime.now(UTC).timestamp()), "days": 30}
    ).encode()
    response = client.post(MONITOR, content=body, headers=headers(body))
    assert response.status_code == 503
    assert "private connection details" not in response.text
