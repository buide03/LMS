"""Test the HMAC-authenticated course summary endpoint for Moodle teacher reports."""

import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import JSON, DateTime, create_engine
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from lms.agent.analytics import course_summary
from lms.agent.main import app
from lms.agent.memory.models import KcMastery, StudentMemory, TutorSession
from lms.agent.rag.models import Vector
from lms.core.config import Settings, get_settings
from lms.core.db import SCHEMA, Base
from lms.core.models import AgentTrace
from tests.agent.analytics.conftest import SQLiteTimestamp

SECRET = "course-report-test-secret"
NOW = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)


@pytest.fixture
def report_db(monkeypatch):
    tables = [
        AgentTrace.__table__,
        KcMastery.__table__,
        StudentMemory.__table__,
        TutorSession.__table__,
    ]
    for table in tables:
        for column in table.c:
            if isinstance(column.type, DateTime):
                monkeypatch.setattr(column, "type", SQLiteTimestamp())
            elif isinstance(column.type, ARRAY | Vector):
                monkeypatch.setattr(column, "type", JSON())
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    ).execution_options(schema_translate_map={SCHEMA: None})
    try:
        with (
            engine.connect() as conn,
            Session(bind=conn, expire_on_commit=False) as session,
        ):
            Base.metadata.create_all(conn, tables=tables)
            conn.commit()
            yield session
    finally:
        engine.dispose()


def _seed(db: Session) -> None:
    db.add_all(
        [
            AgentTrace(
                trace_id=uuid4(),
                agent="tutor",
                session_id="sess-41-a",
                turn_no=1,
                userid=41,
                courseid=7,
                cmid=301,
                mode="exercise",
                started_at=NOW - timedelta(minutes=25),
                ended_at=NOW - timedelta(minutes=24),
                duration_ms=1200,
                status="ok",
                llm_rounds=1,
                tool_calls=1,
                input_tokens=500,
                output_tokens=100,
                cache_read_tokens=0,
                cost_usd_est=0.01,
                guard_flags=[],
                kc_codes=["G9.C1.L1.K1"],
                hint_level=2,
                answer_seeking_blocked=True,
                escalated=False,
                truncated=False,
            ),
            AgentTrace(
                trace_id=uuid4(),
                agent="tutor",
                session_id="sess-41-a",
                turn_no=2,
                userid=41,
                courseid=7,
                cmid=301,
                mode="exercise",
                started_at=NOW - timedelta(minutes=20),
                ended_at=NOW - timedelta(minutes=19),
                duration_ms=900,
                status="ok",
                llm_rounds=1,
                tool_calls=0,
                input_tokens=600,
                output_tokens=90,
                cache_read_tokens=400,
                cost_usd_est=0.01,
                guard_flags=[],
                kc_codes=["G9.C1.L1.K1"],
                hint_level=3,
                answer_seeking_blocked=False,
                escalated=False,
                truncated=False,
            ),
            AgentTrace(
                trace_id=uuid4(),
                agent="tutor",
                session_id="sess-other-course",
                turn_no=1,
                userid=41,
                courseid=99,
                cmid=999,
                mode="reading",
                started_at=NOW - timedelta(minutes=10),
                ended_at=NOW - timedelta(minutes=9),
                duration_ms=500,
                status="ok",
                llm_rounds=1,
                tool_calls=0,
                input_tokens=100,
                output_tokens=50,
                cache_read_tokens=0,
                cost_usd_est=0.001,
                guard_flags=[],
                kc_codes=[],
                hint_level=None,
                answer_seeking_blocked=False,
                escalated=False,
                truncated=False,
            ),
            KcMastery(
                userid=41,
                courseid=7,
                kc_code="G9.C1.L1.K1",
                p_mastery=0.4,
                attempts=4,
                correct=1,
                last_attempt_at=NOW - timedelta(minutes=15),
                trend_7d=-0.1,
            ),
            KcMastery(
                userid=41,
                courseid=7,
                kc_code="G9.C1.L1.K2",
                p_mastery=0.8,
                attempts=5,
                correct=4,
                last_attempt_at=NOW - timedelta(minutes=10),
                trend_7d=0.2,
            ),
            KcMastery(
                userid=42,
                courseid=7,
                kc_code="G9.C1.L1.K1",
                p_mastery=0.9,
                attempts=3,
                correct=3,
                last_attempt_at=NOW - timedelta(minutes=5),
                trend_7d=0.15,
            ),
            StudentMemory(
                id=1,
                userid=41,
                courseid=7,
                type="misconception",
                kc_code="G9.C1.L1.K1",
                content="Nhầm dấu khi chuyển vế.",
                evidence="PRIVATE_EVIDENCE_DO_NOT_EXPOSE",
                confidence="high",
                status="open",
                source="model",
                created_at=NOW - timedelta(days=1),
                last_seen_at=NOW - timedelta(minutes=20),
                expires_at=None,
                embedding=[0.1, 0.2],
            ),
            StudentMemory(
                id=2,
                userid=41,
                courseid=7,
                type="misconception",
                kc_code="G9.C1.L1.K2",
                content="Đã hết hạn.",
                evidence="expired",
                confidence="low",
                status="open",
                source="model",
                created_at=NOW - timedelta(days=10),
                last_seen_at=NOW - timedelta(days=10),
                expires_at=NOW - timedelta(minutes=1),
                embedding=[0.1, 0.2],
            ),
            TutorSession(
                session_id="sess-41-a",
                userid=41,
                courseid=7,
                started_at=NOW - timedelta(minutes=25),
                ended_at=NOW - timedelta(minutes=19),
                cmids=[301],
                lesson_ids=["ontap-lt.C1.L1"],
                trace_ids=[],
                turns=2,
                duration_s=360,
                max_hint_level=3,
                answer_seeking_blocked=1,
                escalations=0,
                off_topic_turns=0,
                summary="Học sinh hỏi cách chuyển vế đổi dấu và còn nhầm dấu trừ.",
                topics=[
                    {
                        "kc_code": "G9.C1.L1.K1",
                        "understanding": "not_yet",
                        "asked_about": "Đổi dấu khi chuyển hạng tử",
                    }
                ],
                needs_teacher_attention={
                    "flag": True,
                    "reason_code": "persistent_struggle",
                },
                writer_status="ok",
            ),
        ]
    )
    db.commit()


@pytest.fixture
def client(report_db, monkeypatch):
    _seed(report_db)
    settings = Settings(
        _env_file=None,
        aitutor_jwt_secret=SecretStr(SECRET),
        rag_warmup=False,
        tutor_memory_enabled=False,
        tutor_escalation_retry_enabled=False,
    )

    @contextmanager
    def fake_session():
        yield report_db

    monkeypatch.setattr(course_summary, "get_session", fake_session)
    monkeypatch.setattr(
        course_summary,
        "datetime",
        SimpleNamespace(now=lambda _tz=None: NOW),
    )
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_settings, None)


def _post(client: TestClient, payload: dict, *, secret: str = SECRET):
    raw = json.dumps(payload).encode()
    sig = course_summary.sign_payload(raw, secret)
    return client.post(
        "/reports/course_summary",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-AITutor-Signature": sig,
        },
    )


def test_course_summary_aggregates_course_and_hides_private_evidence(client):
    response = _post(client, {"courseid": 7, "timestamp": int(NOW.timestamp())})
    assert response.status_code == 200
    body = response.json()
    assert body["courseid"] == 7
    assert set(body["students"]) == {"41", "42"}

    s41 = body["students"]["41"]
    assert s41["tutor_turns"] == 2
    assert s41["tutor_sessions"] == 1
    assert s41["max_hint_level"] == 3
    assert s41["answer_seeking_blocked"] == 1
    assert s41["avg_mastery_pct"] == 60.0
    assert s41["weak_kc_count"] == 1
    assert [m["kc_code"] for m in s41["mastery_items"]] == [
        "G9.C1.L1.K1",
        "G9.C1.L1.K2",
    ]
    assert s41["open_misconceptions"] == [
        {
            "kc_code": "G9.C1.L1.K1",
            "content": "Nhầm dấu khi chuyển vế.",
            "last_seen_at": int((NOW - timedelta(minutes=20)).timestamp()),
        }
    ]
    assert "PRIVATE_EVIDENCE_DO_NOT_EXPOSE" not in response.text
    assert len(s41["recent_sessions"]) == 1
    assert s41["recent_sessions"][0]["attention_reason"] == "persistent_struggle"
    assert s41["recent_sessions"][0]["topics"][0]["understanding"] == "not_yet"


def test_course_summary_filters_single_student(client):
    response = _post(
        client,
        {"courseid": 7, "timestamp": int(NOW.timestamp()), "userid": 42},
    )
    assert response.status_code == 200
    body = response.json()
    assert set(body["students"]) == {"42"}
    assert body["students"]["42"]["avg_mastery_pct"] == 90.0
    assert body["students"]["42"]["tutor_turns"] == 0


def test_course_summary_rejects_bad_signature_and_stale_timestamp(client):
    bad_sig = _post(
        client,
        {"courseid": 7, "timestamp": int(NOW.timestamp())},
        secret="wrong-secret",
    )
    assert bad_sig.status_code == 401

    stale = _post(
        client,
        {"courseid": 7, "timestamp": int((NOW - timedelta(minutes=10)).timestamp())},
    )
    assert stale.status_code == 401


def test_course_summary_rejects_oversized_and_invalid_body(client):
    huge = b'{"courseid":7,"timestamp":1,"pad":"' + (b"x" * 17_000) + b'"}'
    sig = course_summary.sign_payload(huge, SECRET)
    res = client.post(
        "/reports/course_summary",
        content=huge,
        headers={"X-AITutor-Signature": sig},
    )
    assert res.status_code == 413

    bad = b'{"courseid": 0, "timestamp": 1}'
    res2 = client.post(
        "/reports/course_summary",
        content=bad,
        headers={"X-AITutor-Signature": course_summary.sign_payload(bad, SECRET)},
    )
    assert res2.status_code == 422


def test_course_summary_returns_503_on_database_error(client, monkeypatch):
    def broken(*_args, **_kwargs):
        raise OperationalError("SELECT 1", {}, Exception("db down"))

    monkeypatch.setattr(course_summary, "_query", broken)
    response = _post(client, {"courseid": 7, "timestamp": int(NOW.timestamp())})
    assert response.status_code == 503
