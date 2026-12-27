"""Test health reports, usage attribution, and alert deduplication on PostgreSQL."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from lms.agent import cli, guard_monitor, monitor_api, quiz_import, signing
from lms.agent.analytics.domain import VIETNAM, midnight
from lms.agent.analytics.models import AnalyticsRun, NotificationOutbox
from lms.agent.notify import outbox
from lms.agent.tutor import audit
from lms.content.telemetry import content_batch, content_step
from lms.core import llm, tracing
from lms.core.config import Settings, get_settings
from lms.core.llm import router, usage
from lms.core.llm.errors import FailureUsage
from lms.core.models import (
    AgentSpan,
    AgentTrace,
    AgentTracePayload,
    LLMUsage,
    TutorFeedback,
    TutorJudgeScore,
)
from lms.core.tracing import persistence

pytestmark = pytest.mark.db
NOW = datetime(2026, 12, 29, 17, 10, tzinfo=UTC)
DAY_START = NOW - timedelta(minutes=10)


@pytest.fixture
def monitor_db(pg_connection, revisions, migrate_scratch, monkeypatch):
    migrate_scratch(
        pg_connection,
        *(step.module.upgrade for step in reversed(list(revisions.walk_revisions()))),
    )
    for module in (audit, cli, persistence, usage):
        monkeypatch.setattr(module, "get_session", lambda: Session(pg_connection))
    monkeypatch.setattr(cli, "_clock", lambda: NOW)
    monkeypatch.setattr(persistence, "export_trace", lambda trace: None)
    return pg_connection


def add_run(db, agent, start, *, duration=0, status="ok", **fields):
    trace = tracing.Trace(agent, {**fields, "duration_ms": duration}, status=status)
    trace.started_at = start
    trace.ended_at = start + timedelta(milliseconds=duration)
    trace.llm_rounds = 2 if agent == "tutor" else 0
    assert persistence.persist_trace(db, trace)
    return trace


def add_usage(db, created_at, cost, *, trace_id=None, task="ocr", stop="end_turn"):
    db.add(
        LLMUsage(
            task=task,
            trace_id=trace_id,
            created_at=created_at,
            cost_usd_est=Decimal(cost),
            model="fixture",
            request_id=uuid4().hex,
            input_tokens=5,
            output_tokens=3,
            cache_creation_input_tokens=2,
            cache_read_input_tokens=1,
            stop_reason=stop,
        )
    )


def test_monitor_summary_aggregates_and_only_exposes_approved_fields(
    monitor_db, monkeypatch
):
    secret = "monitor-fixture-secret"
    recipient = "student@example.invalid"
    private = "Private Student Name and chat transcript"
    userid = 87312159
    settings = Settings(
        _env_file=None, aitutor_jwt_secret=secret, analytics_admin_email=recipient
    )
    now = NOW
    day = now.astimezone(VIETNAM).date()
    start = midnight(day)
    previous = start - timedelta(minutes=1)
    monkeypatch.setattr(monitor_api, "datetime", SimpleNamespace(now=lambda _: now))
    monkeypatch.setattr(monitor_api, "get_session", lambda: Session(monitor_db))
    monkeypatch.setattr(cli, "_clock", lambda: now)
    with Session(monitor_db) as db, db.begin():
        tutor = add_run(
            db, "tutor", start, duration=400, status="blocked", userid=userid
        )
        other = add_run(db, "tutor", previous, userid=userid)
        add_run(db, "tutor_eval", start, status="error")
        add_usage(db, start, "0.07", trace_id=tutor.trace_id)
        db.add(
            TutorJudgeScore(
                trace_id=tutor.trace_id,
                score_1_5=4,
                passed=True,
                leaks_answer=False,
                protected=True,
                reason=private,
                judge_provider="fixture",
                judge_model="fixture",
                created_at=start,
            )
        )
        db.add_all(
            [
                TutorFeedback(
                    trace_id=tutor.trace_id,
                    userid=userid,
                    rating="up",
                    comment=private,
                    created_at=start,
                    updated_at=start,
                ),
                TutorFeedback(
                    trace_id=other.trace_id,
                    userid=userid,
                    rating="down",
                    comment=private,
                    created_at=start,
                    updated_at=start,
                ),
            ]
        )
        for index in range(22):
            queued = start + (now - start) * index / 22
            alert = guard_monitor.GuardAlert(
                day, f"escalation:{userid + index}", recipient, private
            )
            guard_monitor.enqueue_alerts(db, settings, [alert], queued)
        older = guard_monitor.GuardAlert(
            day - timedelta(days=1), "llm_daily_cost", recipient, private
        )
        guard_monitor.enqueue_alerts(db, settings, [older], previous)
        old_row = db.scalar(
            select(NotificationOutbox).where(NotificationOutbox.alert_key == older.key)
        )
        # Retried historical mail keeps its originating run time when created_at is absent.
        old_row.created_at = None
        old_row.next_attempt_at = now + timedelta(minutes=15)
        other_run = AnalyticsRun(
            id=uuid4(),
            courseid=123,
            run_date=day,
            run_type="weekly",
            mode="live",
            days=7,
            status="completed",
            started_at=now,
        )
        db.add(other_run)
        db.flush()
        outbox.enqueue(
            db,
            other_run.id,
            [{"teacher_id": userid, "to": recipient, "subject": private}],
            now,
        )

    app = FastAPI()
    app.include_router(monitor_api.router)
    app.dependency_overrides[get_settings] = lambda: settings
    raw = json.dumps({"timestamp": int(now.timestamp()), "days": 7}).encode()
    response = TestClient(app).post(
        "/agent-monitor/summary",
        content=raw,
        headers={
            "X-AITutor-Signature": signing.sign_payload(
                raw, secret, signing.MONITOR_SUMMARY
            )
        },
    )
    assert response.status_code == 200
    summary = response.json()
    assert set(summary) == {
        "agents",
        "alerts",
        "alerts_today",
        "tutor_quality",
        "guard",
        "generated_at",
    }
    report = CliRunner().invoke(
        cli.app, ["trace", "agents-report", "--days", "7", "--json"]
    )
    assert report.exit_code == 0, (report.output, report.exception)
    assert summary["agents"] == json.loads(report.output)
    assert any(
        row["agent"] == "tutor_eval" and row["is_eval"] for row in summary["agents"]
    )
    assert summary["tutor_quality"] == [
        {"day": day.isoformat(), "pass_rate": 1.0, "samples": 1, "up": 1, "down": 0},
        {
            "day": previous.astimezone(VIETNAM).date().isoformat(),
            "pass_rate": None,
            "samples": 0,
            "up": 0,
            "down": 1,
        },
    ]
    assert summary["guard"][0]["turns"] == 1
    assert summary["alerts_today"] == 22
    alerts = summary["alerts"]
    assert len(alerts) == 20
    for alert in alerts:
        assert set(alert) == {"type", "title", "status", "created_at"}
        assert alert["type"] == "escalation"
        assert alert["status"] == "queued"
    dates = [datetime.fromisoformat(alert["created_at"]) for alert in alerts]
    assert dates == sorted(dates, reverse=True)
    assert dates[-1] == start + (now - start) * 2 / 22
    for sensitive in (
        recipient,
        private,
        str(userid),
        "userid",
        "courseid",
        "trace_id",
        "teacher_id",
    ):
        assert sensitive not in response.text


def test_agents_report_uses_vietnam_day_usage_and_percentiles(monitor_db):
    with Session(monitor_db) as db, db.begin():
        tutor = add_run(db, "tutor", DAY_START, duration=400, status="fallback")
        first = add_run(
            db, "content", DAY_START, duration=100, book="fixture", step="ocr"
        )
        second = add_run(db, "content", DAY_START, duration=300, status="error")
        add_run(db, "rag_ingest", DAY_START - timedelta(seconds=1))
        add_usage(db, DAY_START, "0.15", trace_id=first.trace_id, stop="refusal")
        add_usage(db, DAY_START, "0.35", trace_id=second.trace_id, stop="max_tokens")
        add_usage(db, DAY_START, "0.07", trace_id=tutor.trace_id, task="online_judge")
        add_usage(db, DAY_START, "0.25")
        add_usage(db, DAY_START, "0.05", trace_id=uuid4())
        add_usage(db, DAY_START, "0.12", task="analytics_report")
        add_usage(db, DAY_START - timedelta(seconds=1), "0.42", task="memory")
        assert db.get(AgentTrace, first.trace_id).fields == {
            "book": "fixture",
            "step": "ocr",
        }

    runner = CliRunner()
    table = runner.invoke(cli.app, ["trace", "agents-report", "--days", "1"])
    assert table.exit_code == 0, (table.output, table.exception)
    assert "Ngày" in table.output and "(không trace) ocr" in table.output
    assert "rag_ingest" not in table.output
    result = runner.invoke(cli.app, ["trace", "agents-report", "--days", "2", "--json"])
    assert result.exit_code == 0, (result.output, result.exception)
    rows = {
        (row["day"], row["agent"], row["task"]): row
        for row in json.loads(result.output)
    }
    today = "2026-12-30"
    content = rows[today, "content", None]
    assert (content["runs"], content["errors"], content["error_rate"]) == (2, 1, 0.5)
    assert (content["p50_ms"], content["p95_ms"]) == (200, 290)
    assert (
        content["llm_rounds"],
        content["input_tokens"],
        content["output_tokens"],
    ) == (2, 16, 6)
    assert (content["refusals"], content["truncations"]) == (1, 1)
    assert Decimal(content["cost_usd"]) == Decimal("0.50")
    tutor = rows[today, "tutor", None]
    assert tutor["errors"] == 0 and tutor["llm_rounds"] == 2
    assert Decimal(tutor["cost_usd"]) == Decimal("0.07")
    orphaned = rows[today, "(không trace)", "ocr"]
    assert orphaned["runs"] == 0 and orphaned["llm_rounds"] == 2
    assert orphaned["error_rate"] is None and orphaned["p95_ms"] is None
    assert (orphaned["blocked"], orphaned["fallbacks"], orphaned["is_eval"]) == (
        0,
        0,
        False,
    )
    assert Decimal(orphaned["cost_usd"]) == Decimal("0.30")
    assert (today, "(không trace)", "analytics_report") in rows
    assert ("2026-12-29", "(không trace)", "memory") in rows
    assert ("2026-12-29", "rag_ingest", None) in rows


def test_agent_health_distinguishes_system_errors_guard_outcomes_and_eval(
    monitor_db, monkeypatch
):
    settings = Settings(
        _env_file=None, trace_agent_error_rate=0, trace_agent_min_runs=5
    )
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    with Session(monitor_db) as db, db.begin():
        for status in ("ok", "blocked", "fallback", "refused", "client_disconnected"):
            add_run(db, "tutor", DAY_START, status=status)
        for _ in range(5):
            add_run(db, "tutor_eval", DAY_START, status="error")

    runner = CliRunner()
    dry_run = runner.invoke(cli.app, ["trace", "guard-alerts"])
    assert dry_run.exit_code == 0, (dry_run.output, dry_run.exception)
    assert "Cảnh báo=0" in dry_run.output

    with Session(monitor_db) as db, db.begin():
        add_run(db, "tutor", DAY_START, status="error")
        add_run(db, "tutor", DAY_START, status="warming_up")

    dry_run = runner.invoke(cli.app, ["trace", "guard-alerts"])
    assert dry_run.exit_code == 0, (dry_run.output, dry_run.exception)
    assert "agent_error_rate:tutor " in dry_run.output
    assert "2/7 lượt lỗi (28.6%)" in dry_run.output
    assert "Cảnh báo=1" in dry_run.output
    assert "tutor_eval" not in dry_run.output

    report = runner.invoke(cli.app, ["trace", "agents-report", "--days", "1"])
    assert report.exit_code == 0, (report.output, report.exception)
    assert "tutor_eval (eval)" in report.output
    assert "Chặn  Dự phòng  Từ chối" in report.output
    result = runner.invoke(cli.app, ["trace", "agents-report", "--days", "1", "--json"])
    assert result.exit_code == 0, (result.output, result.exception)
    rows = {row["agent"]: row for row in json.loads(result.output)}
    tutor = rows["tutor"]
    assert tutor["is_eval"] is False
    assert (tutor["runs"], tutor["errors"], tutor["error_rate"]) == (7, 2, 2 / 7)
    assert (tutor["blocked"], tutor["fallbacks"], tutor["refusals"]) == (1, 1, 1)
    eval_row = rows["tutor_eval"]
    assert eval_row["is_eval"] is True
    assert (eval_row["runs"], eval_row["errors"], eval_row["error_rate"]) == (5, 5, 1)


def test_agent_alerts_use_thresholds_and_existing_outbox(monitor_db, monkeypatch):
    settings = Settings(
        _env_file=None,
        analytics_admin_email="admin@example.invalid",
        trace_daily_cost_alert_usd=Decimal("0.9"),
    )
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(tracing, "MAX_SPANS", 2)
    with tracing.trace_context():
        trace = tracing.start_trace("content", book="private-doc", step="ocr")
        trace.started_at = DAY_START - timedelta(seconds=1)
        with tracing.span("content.ocr"):
            with content_batch(1, 1) as batch:
                batch.record(ok=False)
            with content_batch(1, 1) as batch:
                batch.record(ok=False)
        trace.ended_at = DAY_START
        trace.fields["duration_ms"] = 1000

    with Session(monitor_db) as db, db.begin():
        persistence.persist_trace(db, trace)
        for agent, total, failed in (
            ("content", 4, 1),
            ("rag_ingest", 6, 1),
            ("teacher_upload", 4, 4),
        ):
            for i in range(total):
                add_run(db, agent, DAY_START, status="error" if i < failed else "ok")
        add_run(db, "rag_ingest", DAY_START - timedelta(seconds=1), status="error")
        other_batch = add_run(db, "content", DAY_START)
        db.add(
            AgentSpan(
                span_id=uuid4(),
                trace_id=other_batch.trace_id,
                name="content.batch",
                started_at=DAY_START,
                duration_ms=0,
                status="ok",
                attrs={"errored": 0},
                attrs_dropped=0,
            )
        )
        run_date = (DAY_START - timedelta(days=1)).date()
        expected_runs = []
        for courseid, status, started_at, finished_at in (
            (1, "failed", DAY_START - timedelta(minutes=1), DAY_START),
            (2, "waiting", DAY_START, None),
            (3, "completed", DAY_START, NOW),
            (
                4,
                "failed",
                DAY_START - timedelta(days=1),
                DAY_START - timedelta(seconds=1),
            ),
        ):
            run_id = uuid4()
            db.add(
                AnalyticsRun(
                    id=run_id,
                    courseid=courseid,
                    run_date=run_date,
                    run_type="daily_digest",
                    mode="live",
                    days=1,
                    status=status,
                    started_at=started_at,
                    finished_at=finished_at,
                    error="private@example.invalid",
                )
            )
            if courseid in (1, 2):
                expected_runs.append(f"analytics_run_failed:{run_id}")
        add_usage(db, DAY_START - timedelta(seconds=1), "3.0")
        add_usage(db, DAY_START, "0.5", trace_id=other_batch.trace_id)
        add_usage(db, DAY_START, "0.5")

    expected = {
        "agent_error_rate:content",
        "llm_daily_cost",
        f"content_batch_errors:{trace.trace_id}",
        *expected_runs,
    }
    runner = CliRunner()
    for count in (len(expected), 0):
        result = runner.invoke(cli.app, ["trace", "guard-alerts", "--send"])
        assert result.exit_code == 0, (result.output, result.exception)
        assert f"Đã xếp hàng={count}" in result.output
    with Session(monitor_db) as db, db.begin():
        rows = db.scalars(select(NotificationOutbox)).all()
        assert {row.alert_key for row in rows} == expected
        assert all("private" not in row.payload["text"] for row in rows)
        batch = next(
            row for row in rows if row.alert_key.startswith("content_batch_errors:")
        )
        assert "2 mục" in batch.payload["text"]
        assert trace.truncated
        for budget in (Decimal(0), Decimal(1), Decimal(2)):
            below = settings.model_copy(update={"trace_daily_cost_alert_usd": budget})
            assert "llm_daily_cost" not in {
                alert.key for alert in guard_monitor.guard_alerts(db, below, NOW)
            }


def test_content_trace_and_truncation_persist_with_bounded_spans(
    monitor_db, monkeypatch
):
    monkeypatch.setattr(tracing, "MAX_SPANS", 2)
    settings = Settings(_env_file=None)
    with content_step(settings, "kc", "fixture") as stage:
        for _ in range(5):
            with content_batch(1, 1) as batch:
                batch.record(ok=True)
        trace_id = stage.trace.trace_id
    with Session(monitor_db) as db:
        trace = db.get(AgentTrace, trace_id)
        assert trace.truncated and trace.fields == {"book": "fixture", "step": "kc"}
        assert (
            len(
                db.scalars(
                    select(AgentSpan).where(AgentSpan.trace_id == trace_id)
                ).all()
            )
            == 2
        )


def test_batch_usage_is_linked_once_when_results_are_reloaded(monitor_db, monkeypatch):
    response = llm.LLMResponse(
        provider="anthropic",
        model="fixture",
        request_id="message-1",
        text="{}",
        tool_calls=[],
        stop="end_turn",
        usage=llm.Usage(input_tokens=10, output_tokens=2),
        assistant_message=llm.Message("assistant", []),
    )
    provider = SimpleNamespace(
        batch_results=lambda _: SimpleNamespace(
            items={"ocr_1": llm.BatchItemResult("succeeded", response)},
        )
    )
    monkeypatch.setattr(router, "_provider", lambda _: provider)
    usage.store_batch("batch-1", "anthropic", "ocr", {"ocr_1": "fixture"})
    settings = Settings(_env_file=None)
    with content_step(settings, "ocr", "fixture") as first:
        llm.batch_results("batch-1")
    with content_step(settings, "ocr", "fixture") as resumed:
        llm.batch_results("batch-1")
    assert first.trace.llm_rounds == 1 and resumed.trace.llm_rounds == 0
    with Session(monitor_db) as db:
        [row] = db.scalars(select(LLMUsage)).all()
        assert row.trace_id == first.trace.trace_id and row.input_tokens == 10


@pytest.mark.parametrize("capture", [False, True])
def test_teacher_upload_traces_authenticated_scope_and_redacts_optional_payload(
    monitor_db,
    monkeypatch,
    capture,
):
    secret = "test-teacher-upload"
    settings = Settings(
        _env_file=None,
        aitutor_jwt_secret=secret,
        trace_capture_content=capture,
        llm_default_provider="anthropic",
    )
    monkeypatch.setattr(router, "get_settings", lambda: settings)
    app = FastAPI()
    app.include_router(quiz_import.router)
    app.dependency_overrides[get_settings] = lambda: settings
    private = "fixture@example.invalid"
    document = f"Bài tập. Liên hệ {private}. " + "Tính 1 + 1. " * 3500
    draft = json.dumps(
        {
            "suggested_title": "Bài tập",
            "questions": [
                {
                    "type": "short",
                    "stem_md": "Tính 1 + 1.",
                    "choices": [],
                    "answer": "2",
                    "tolerance": None,
                    "solution_md": "Cộng hai số được 2.",
                    "kc_code": None,
                    "difficulty": "easy",
                }
            ],
        }
    )
    token_limits = []

    def create(request):
        token_limits.append(request.request.max_tokens)
        if request.request.max_tokens == 8192:
            exc = llm.LLMTruncated("Synthetic truncation")
            exc.usage_metadata = FailureUsage(
                "anthropic",
                "fixture",
                "truncated",
                "max_tokens",
                llm.Usage(input_tokens=1),
            )
            raise exc
        return llm.LLMResponse(
            provider="anthropic",
            model="fixture",
            request_id="successful",
            text=draft,
            tool_calls=[],
            stop="end_turn",
            usage=llm.Usage(input_tokens=2, output_tokens=3),
            assistant_message=llm.Message("assistant", []),
        )

    monkeypatch.setattr(router, "_provider", lambda _: SimpleNamespace(create=create))

    def send(client, *, signature=None, **values):
        body = json.dumps(
            {
                "courseid": 7,
                "userid": 42,
                "timestamp": int(datetime.now(UTC).timestamp()),
                **values,
            },
        ).encode()
        return client.post(
            "/quiz/extract",
            content=body,
            headers={
                "X-AITutor-Signature": signature
                or quiz_import.sign_payload(body, secret),
            },
        )

    with TestClient(app) as client:
        response = send(client, pasted_text=document)
        assert response.status_code == 200, response.text
        assert send(client, file_b64="!").status_code == 400
        assert send(client, pasted_text=document, signature="bad").status_code == 401
    assert token_limits == [8192, 16384]

    with Session(monitor_db) as db:
        traces = db.scalars(select(AgentTrace).order_by(AgentTrace.started_at)).all()
        ok, bad_file, unauthenticated = traces
        assert {row.agent for row in traces} == {"teacher_upload"}
        assert (ok.courseid, ok.userid, ok.llm_rounds, ok.status) == (7, 42, 2, "ok")
        assert (
            bad_file.courseid,
            bad_file.userid,
            bad_file.status,
            bad_file.error_type,
        ) == (
            7,
            42,
            "error",
            "TeacherUploadError",
        )
        assert unauthenticated.courseid is unauthenticated.userid is None
        assert unauthenticated.status == "error"
        steps = db.scalars(
            select(AgentSpan)
            .where(AgentSpan.trace_id == ok.trace_id)
            .order_by(AgentSpan.started_at)
        ).all()
        assert [step.name for step in steps] == [
            "teacher_upload.read_file",
            "teacher_upload.extract_questions",
            "llm.call",
            "llm.call",
            "teacher_upload.validate",
        ]
        assert [step.status for step in steps if step.name == "llm.call"] == [
            "error",
            "ok",
        ]
        assert all(private not in str(step.attrs) for step in steps)
        assert set(db.scalars(select(LLMUsage.trace_id))) == {ok.trace_id}
        payloads = db.scalars(select(AgentTracePayload)).all()
        if capture:
            [payload] = payloads
            assert payload.kind == "prompt" and payload.trace_id == ok.trace_id
            serialized = json.dumps(payload.payload, ensure_ascii=False)
            assert "Bài tập." in serialized and private not in serialized
            assert payload.payload["truncated"] and len(serialized.encode()) <= 32768
        else:
            assert not payloads
