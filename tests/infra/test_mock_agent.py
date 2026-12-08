import json
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from infra.dev import mock_agent


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer"}, {"Authorization": "Basic ZGVtbw=="}],
)
def test_chat_requires_bearer(headers):
    response = TestClient(mock_agent.app).post(
        "/tutor/chat", json={"cmid": 12}, headers=headers
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("book_cmid", [None, "42"])
def test_chat_streams_markdown_math_and_lesson_link(monkeypatch, book_cmid):
    if book_cmid is None:
        monkeypatch.delenv("MOCK_BOOK_CMID", raising=False)
    else:
        monkeypatch.setenv("MOCK_BOOK_CMID", book_cmid)
    monkeypatch.setattr(mock_agent.asyncio, "sleep", AsyncMock())

    response = TestClient(mock_agent.app).post(
        "/tutor/chat",
        json={"cmid": 12},
        headers={"Authorization": "Bearer synthetic-token"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    fragments = response.text.strip().split("\n\n")
    assert len(fragments) > 2
    assert fragments[-1] == "event: done\ndata: {}"
    text = "".join(
        json.loads(fragment.removeprefix("data: ")) for fragment in fragments[:-1]
    )
    assert "**Cùng ôn lại công thức nhé!**" in text
    assert r"$x^2 = x \times x$" in text
    assert r"$$\frac{6}{2} = 3$$" in text
    assert f"lesson:{book_cmid or 12}#tutor-demo" in text


def test_moodle_browser_can_send_authorization():
    response = TestClient(mock_agent.app).options(
        "/tutor/chat",
        headers={
            "Origin": "http://localhost:8080",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Authorization, Content-Type",
        },
    )

    assert response.status_code == 200
    assert "authorization" in response.headers["access-control-allow-headers"].lower()
