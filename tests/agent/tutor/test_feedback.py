"""Exercise the Tutor feedback HTTP contract and its PostgreSQL storage."""

import base64
import hmac
import json
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from redis.exceptions import RedisError
from sqlalchemy import inspect, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from lms.agent import cli, main
from lms.agent.analytics.domain import VIETNAM
from lms.agent.tutor import api, audit, feedback
from lms.agent.tutor.auth import InMemoryReplayStore
from lms.core import tracing
from lms.core.config import Settings, get_settings
from lms.core.models import TutorFeedback, TutorJudgeScore
from lms.core.tracing import otlp

SECRET = "feedback-test-secret"


def bearer(**claims):
    def encode(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    payload = {
        "sub": "42",
        "courseid": 8,
        "cmid": 10,
        "role": "student",
        "exp": int(time.time()) + 60,
        "jti": uuid4().hex,
        **claims,
    }
    signed = f"{encode({'alg': 'HS256', 'typ': 'JWT'})}.{encode(payload)}"
    signature = base64.urlsafe_b64encode(
        hmac.digest(SECRET.encode(), signed.encode(), "sha256")
    )
    return {"Authorization": f"Bearer {signed}.{signature.decode().rstrip('=')}"}


@pytest.fixture
def client(monkeypatch):
    settings = Settings(_env_file=None, aitutor_jwt_secret=SECRET)
    store = InMemoryReplayStore()
    monkeypatch.setitem(main.app.dependency_overrides, get_settings, lambda: settings)
    monkeypatch.setitem(
        main.app.dependency_overrides, api.get_replay_store, lambda: store
    )
    return TestClient(main.app)


@pytest.fixture
def feedback_db(pg_connection, revisions, migrate_scratch, monkeypatch):
    assert revisions.get_current_head() == "20261227_02"
    assert revisions.get_revision("20261227_02").down_revision == "20261227_01"
    migrate_scratch(
        pg_connection,
        *(step.module.upgrade for step in reversed(list(revisions.walk_revisions()))),
    )
    for module in (audit, feedback, cli):
        monkeypatch.setattr(module, "get_session", lambda: Session(pg_connection))
    monkeypatch.setattr(otlp, "_tracer", lambda: None)
    return pg_connection


def record_trace(*, started_at=None, userid=42, courseid=8, agent="tutor"):
    trace = tracing.Trace(agent, {"userid": userid, "courseid": courseid, "cmid": 10})
    trace.started_at = trace.ended_at = started_at or datetime.now(UTC)
    trace.fields["duration_ms"] = 0
    audit.TurnAudit(None, "", trace).persist()
    return trace.trace_id


def post(client, trace_id, rating="up", comment=None, headers=None):
    return client.post(
        "/tutor/feedback",
        json={"trace_id": str(trace_id), "rating": rating, "comment": comment},
        headers=headers if headers is not None else bearer(),
    )


@pytest.mark.parametrize(
    "invalid",
    [
        {"trace_id": "bad-uuid"},
        {"trace_id": 123},
        {"rating": "neutral"},
        {"comment": 50},
        {"comment": "à" * 501},
        {"userid": 42},
    ],
)
def test_strict_feedback_validation(client, invalid):
    data = {"trace_id": str(uuid4()), "rating": "up", "comment": None, **invalid}
    reply = client.post("/tutor/feedback", json=data, headers=bearer())
    assert reply.status_code == 422


def test_feedback_rejects_missing_and_replayed_token(client, monkeypatch):
    monkeypatch.setattr(api, "save_feedback", lambda *_: True)
    trace_id = uuid4()
    headers = bearer()
    assert post(client, trace_id, headers={}).status_code == 401
    assert post(client, trace_id, headers=headers).json() == {"ok": True}
    replay = post(client, trace_id, headers=headers)
    assert replay.status_code == 401
    assert replay.headers["WWW-Authenticate"] == "Bearer"


def test_feedback_requires_working_replay_store(client, monkeypatch):
    class UnavailableReplay:
        def claim(self, *_):
            raise RedisError

    monkeypatch.setitem(
        main.app.dependency_overrides, api.get_replay_store, UnavailableReplay
    )
    assert post(client, uuid4()).status_code == 503


def test_feedback_database_error_does_not_log_comment(client, monkeypatch, caplog):
    private_comment = "demo@example.invalid"

    def unavailable(*_):
        raise OperationalError(
            "insert", [private_comment], RuntimeError(private_comment)
        )

    monkeypatch.setattr(feedback, "get_session", unavailable)
    assert post(client, uuid4(), "down", private_comment).status_code == 503
    assert "tutor_feedback_write_failed type=OperationalError" in caplog.text
    assert private_comment not in caplog.text


@pytest.mark.db
def test_feedback_upsert_changes_vote_and_redacts_comment(client, feedback_db, caplog):
    trace_id = record_trace()
    for _ in range(2):
        reply = post(client, trace_id)
        assert reply.json() == {"ok": True}
    [initial] = feedback_db.execute(select(TutorFeedback.__table__)).all()
    assert initial.userid == 42 and initial.rating == "up" and initial.comment is None

    comment = "Email demo&#64;example.invalid, điện thoại 0912345678."
    assert post(client, trace_id, "down", comment).json() == {"ok": True}
    [changed] = feedback_db.execute(select(TutorFeedback.__table__)).all()
    assert changed.rating == "down"
    assert changed.created_at == initial.created_at
    assert changed.updated_at > initial.updated_at
    assert "[đã ẩn email]" in changed.comment
    assert "example.invalid" not in changed.comment
    assert "0912345678" not in changed.comment
    assert "example.invalid" not in caplog.text

    assert post(client, trace_id).json() == {"ok": True}
    [changed_again] = feedback_db.execute(select(TutorFeedback.__table__)).all()
    assert (changed_again.rating, changed_again.comment) == ("up", None)


@pytest.mark.db
def test_feedback_ineligible_traces_all_look_missing(client, feedback_db):
    missing = post(client, uuid4())
    assert missing.status_code == 404
    for trace_id in (
        record_trace(userid=99),
        record_trace(courseid=9),
        record_trace(agent="analytics"),
        record_trace(started_at=datetime.now(UTC) - timedelta(days=7, seconds=1)),
    ):
        denied = post(client, trace_id)
        assert (denied.status_code, denied.json()) == (404, missing.json())
    assert feedback_db.execute(select(TutorFeedback.__table__)).first() is None


@pytest.mark.db
def test_feedback_survives_phoenix_error_and_prunes_with_trace(
    client, feedback_db, monkeypatch, caplog, revisions, migrate_scratch, pg_schema
):
    trace_id = record_trace(started_at=datetime.now(UTC) - timedelta(days=6))

    def offline():
        raise OSError("OTLP unavailable")

    monkeypatch.setattr(otlp, "_tracer", offline)
    reply = post(client, trace_id, "down", "demo@example.invalid")
    assert reply.json() == {"ok": True}
    assert "tutor_evaluator_otlp_queue_failed type=OSError" in caplog.text
    assert "demo@example.invalid" not in caplog.text
    assert feedback_db.scalar(select(TutorFeedback.rating)) == "down"

    pruned = CliRunner().invoke(cli.app, ["trace", "prune", "--older-than", "5d"])
    assert pruned.exit_code == 0, pruned.exception
    assert "deleted=1" in pruned.output
    assert feedback_db.scalar(select(TutorFeedback.rating)) is None
    migrate_scratch(feedback_db, revisions.get_revision("20261227_02").module.downgrade)
    assert not inspect(feedback_db).has_table("tutor_feedback", schema=pg_schema)


@pytest.mark.db
def test_judge_report_counts_feedback_on_trace_day_even_without_scores(
    client, feedback_db
):
    now = datetime.now(UTC)
    yesterday = now - timedelta(days=1)
    both = record_trace(started_at=now)
    feedback_only = record_trace(started_at=yesterday)
    with Session(feedback_db) as session, session.begin():
        session.add(
            TutorJudgeScore(
                trace_id=both,
                score_1_5=4,
                passed=True,
                leaks_answer=False,
                protected=False,
                reason="Fixture",
                judge_provider="anthropic",
                judge_model="fixture",
            )
        )
    assert post(client, both).json() == {"ok": True}
    assert post(client, both, "down").json() == {"ok": True}
    assert post(client, feedback_only).json() == {"ok": True}
    assert post(client, record_trace(started_at=yesterday), "down").json() == {
        "ok": True
    }

    report = CliRunner().invoke(cli.app, ["trace", "judge-report", "--days", "2"])
    assert report.exit_code == 0, report.exception
    header, today_row, yesterday_row = report.output.splitlines()
    assert "👍" in header and "👎" in header
    assert today_row.split() == [
        str(now.astimezone(VIETNAM).date()),
        "1",
        "100.0%",
        "4.00",
        "0",
        "0",
        "1",
        "0.0%",
    ]
    assert yesterday_row.split() == [
        str(yesterday.astimezone(VIETNAM).date()),
        "0",
        "—",
        "—",
        "0",
        "1",
        "1",
        "50.0%",
    ]
