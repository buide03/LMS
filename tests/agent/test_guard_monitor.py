"""Exercise daily Tutor metrics and the existing analytics email queue."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from lms.agent import cli, guard_monitor
from lms.agent.analytics.domain import GateError
from lms.agent.analytics.models import AnalyticsRun, NotificationOutbox
from lms.agent.tutor import audit
from lms.agent.tutor.auth import Claims
from lms.core import tracing
from lms.core.config import Settings


@pytest.mark.db
@pytest.mark.asyncio
async def test_daily_report_alert_thresholds_and_outbox(
    pg_connection, revisions, migrate_scratch, monkeypatch, tmp_path
):
    db = pg_connection
    migrate_scratch(
        db,
        *(step.module.upgrade for step in reversed(list(revisions.walk_revisions()))),
    )
    # Moodle and the agent share a database in Compose. A temporary Moodle table
    # lets this test exercise the real query without touching a Moodle installation.
    db.execute(
        text("""
        CREATE TEMP TABLE mdl_local_aitutor_escalation (
            id bigint PRIMARY KEY, courseid bigint, timecreated bigint, status text
        )
    """)
    )
    now = datetime(2026, 12, 18, 18, 0, tzinfo=UTC)
    opened = int(now.timestamp())
    db.execute(
        text("""
        INSERT INTO mdl_local_aitutor_escalation VALUES
        (1, 12, :overdue, 'open'), (2, 12, :boundary, 'open'),
        (3, 12, :overdue, 'acknowledged')
    """),
        {"overdue": opened - 1861, "boundary": opened - 1800},
    )
    monkeypatch.setattr(audit, "get_session", lambda: Session(db))
    monkeypatch.setattr(cli, "get_session", lambda: Session(db))
    monkeypatch.setattr(cli, "_clock", lambda: now)
    settings = Settings(
        _env_file=None,
        analytics_admin_email="admin@example.invalid",
        analytics_email_dir=tmp_path,
        trace_guard_fail_closed_threshold=0,
    )
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    claims = Claims(sub="42", courseid=12, cmid=40, role="student", exp=1, jti="test")
    for age, agent in ((0, "tutor"), (1, "tutor"), (0, "tutor_eval")):
        with tracing.trace_context():
            trace = tracing.start_trace(agent)
            trace.started_at = now - timedelta(days=age)
            record = audit.TurnAudit(claims, "fixture", trace)
            if age == 0:
                trace.status = "fallback"
                for rule in (
                    "wellbeing",
                    "injection",
                    "abuse",
                    "llm_refusal",
                    "exam_active",
                ):
                    record.guard("G2", rule, "test")
                record.tool("escalate_to_teacher", {}, None, 0)
                record.tool(
                    "get_attempt_detail", {}, "ANSWER_HIDDEN_ATTEMPT_IN_PROGRESS", 0
                )
                with tracing.span("output_guard", result="regenerate"):
                    pass
                for _ in range(2):
                    with tracing.span(
                        "leak_judge", verdict="unverified", fail_closed=True
                    ):
                        pass
                    with tracing.span(
                        "leak_judge", verdict="semantic", fail_closed=False
                    ):
                        pass
            record.persist()

    with Session(db) as session:
        today, yesterday = guard_monitor.guard_days(session, now, 7)
        assert today.day.isoformat() == "2026-12-19"
        assert today == guard_monitor.GuardDay(today.day, *([1] * 12))
        assert yesterday.turns == 1 and yesterday.fallback_rate == 0
        at_threshold = settings.model_copy(
            update={"trace_guard_fail_closed_threshold": 1}
        )
        assert {
            alert.key
            for alert in guard_monitor.guard_alerts(session, at_threshold, now)
        } == {"fallback_spike", "escalation:1"}
        assert {
            alert.key
            for alert in guard_monitor.guard_alerts(
                session, settings, now - timedelta(seconds=1)
            )
        } == {"escalation:1"}

    runner = CliRunner()
    dry_run = runner.invoke(cli.app, ["trace", "guard-alerts"])
    assert dry_run.exit_code == 0 and "Đã xếp hàng=0" in dry_run.output
    for expected in (3, 0):
        result = runner.invoke(cli.app, ["trace", "guard-alerts", "--send"])
        assert result.exit_code == 0 and f"Đã xếp hàng={expected}" in result.output
    report = runner.invoke(cli.app, ["trace", "guard-report", "--days", "365"])
    assert report.exit_code == 0 and "ANSWER_HIDDEN" in report.output
    assert runner.invoke(cli.app, ["trace", "guard-alerts", "--deliver"]).exit_code == 2

    with Session(db, expire_on_commit=False) as session:
        alerts = guard_monitor.guard_alerts(session, settings, now)
        with pytest.raises(GateError, match="analytics_admin_email_required"):
            guard_monitor.enqueue_alerts(
                session,
                settings.model_copy(update={"analytics_admin_email": None}),
                alerts,
                now,
            )
        delayed = now + timedelta(days=2)
        stale = [
            alert
            for alert in guard_monitor.guard_alerts(session, settings, delayed)
            if alert.key.startswith("escalation:")
        ]
        assert (
            guard_monitor.enqueue_alerts(session, settings, stale, delayed) == 1
        )  # ID 2 now exceeds 30 minutes.
        assert guard_monitor.enqueue_alerts(session, settings, stale, delayed) == 0
        session.commit()
        rows = session.scalars(select(NotificationOutbox).join(AnalyticsRun)).all()
        assert {row.alert_key for row in rows} == {
            "leak_fail_closed",
            "fallback_spike",
            "escalation:1",
            "escalation:2",
        }
        assert all(
            row.status == "queued"
            and row.payload["to"] == settings.analytics_admin_email
            for row in rows
        )
        await guard_monitor.deliver_alerts(session, settings, lambda: delayed)
        await guard_monitor.deliver_alerts(session, settings, lambda: delayed)
        assert all(row.status == "sent" and row.attempts == 1 for row in rows)
        assert len(list(tmp_path.glob("*.eml"))) == 4
