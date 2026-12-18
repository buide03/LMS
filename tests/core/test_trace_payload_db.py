"""Verify migration, isolated writes, viewing, and retention on PostgreSQL."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import Text, func, inspect, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from lms.agent import cli
from lms.agent.tutor import audit
from lms.agent.tutor.auth import Claims
from lms.core import tracing
from lms.core.models import AgentTrace, AgentTracePayload, ChatMessage


@pytest.fixture
def migrated(pg_connection, revisions, migrate_scratch):
    head = revisions.get_revision("20261218_10")
    assert head.down_revision == "20261218_09"
    migrate_scratch(
        pg_connection,
        *(step.module.upgrade for step in reversed(list(revisions.walk_revisions()))),
    )
    return head.module


@pytest.mark.db
def test_payload_view_prune_and_cascade(
    migrated, monkeypatch, pg_connection, pg_schema, migrate_scratch
):
    db = pg_connection
    monkeypatch.setattr(audit, "get_session", lambda: Session(db))
    monkeypatch.setattr(cli, "get_session", lambda: Session(db))
    now = datetime.now(UTC)
    ids = []
    for age in (0, 31, 91):
        with tracing.trace_context():
            trace = tracing.start_trace("tutor")
            trace.started_at = now - timedelta(days=age)
            record = audit.TurnAudit(None, "", trace, capture_content=True)
            record.payload("reasoning", {"text": "fixture: demo@example.invalid"})
            record.payload("prompt", {"text": 'đ"' * 20_000})
            record.persist()
            record.persist()
            ids.append(trace.trace_id)
    with Session(db) as session, session.begin():
        session.execute(
            update(AgentTracePayload)
            .where(AgentTracePayload.trace_id == ids[1])
            .values(created_at=now - timedelta(days=31))
        )
        rows = session.scalars(
            select(AgentTracePayload).where(AgentTracePayload.trace_id == ids[0])
        ).all()
        assert len(rows) == 2
        contents = {row.kind: row.payload for row in rows}
        assert "demo@example.invalid" not in contents["reasoning"]["text"]
        assert contents["prompt"]["truncated"] is True
        assert (
            session.scalar(
                select(
                    func.max(func.octet_length(AgentTracePayload.payload.cast(Text)))
                )
            )
            <= 32768
        )

    runner = CliRunner()
    shown = runner.invoke(cli.app, ["trace", "show", str(ids[0]), "--with-payload"])
    assert shown.exit_code == 0, shown.output
    assert "reasoning\n" in shown.output and "fixture:" in shown.output
    plain = runner.invoke(cli.app, ["trace", "show", str(ids[0])])
    assert "fixture:" not in plain.output
    for args, expected in (
        (["--dry-run"], "would_delete=1 payloads_would_delete=4"),
        ([], "deleted=1 payloads_deleted=4"),
        ([], "deleted=0 payloads_deleted=0"),
    ):
        result = runner.invoke(cli.app, ["trace", "prune", *args])
        assert result.exit_code == 0 and expected in result.output
    with Session(db) as session:
        assert session.get(AgentTrace, ids[1]) is not None
        assert session.get(AgentTrace, ids[2]) is None
        assert session.scalar(select(func.count()).select_from(AgentTracePayload)) == 2
    db.execute(
        text(f"DELETE FROM {pg_schema}.agent_trace WHERE trace_id = :trace_id"),
        {"trace_id": ids[0]},
    )
    assert not db.scalar(select(func.count()).select_from(AgentTracePayload))
    migrate_scratch(db, migrated.downgrade)
    assert not inspect(db).has_table("agent_trace_payload", schema=pg_schema)


@pytest.mark.db
def test_rejected_payload_insert_rolls_back_only_content(
    migrated, monkeypatch, pg_connection, pg_schema
):
    db = pg_connection
    monkeypatch.setattr(audit, "get_session", lambda: Session(db))
    db.execute(
        text(
            f"ALTER TABLE {pg_schema}.agent_trace_payload ADD CHECK (kind != 'answer')"
        )
    )
    trace = tracing.Trace("tutor")
    claims = Claims(sub="42", courseid=12, cmid=40, role="student", exp=1, jti="test")
    record = audit.TurnAudit(claims, "fixture", trace, capture_content=True)
    record.chat("assistant", "Gợi ý để học tiếp.", [])
    record.persist()
    with Session(db) as session:
        assert session.get(AgentTrace, trace.trace_id) is not None
        assert session.scalar(select(ChatMessage.content)) == "Gợi ý để học tiếp."
        assert not session.scalar(select(func.count()).select_from(AgentTracePayload))


@pytest.mark.db
def test_payload_fk_check_and_size_check(migrated, pg_connection):
    with Session(pg_connection) as session, session.begin():
        trace_id = uuid4()
        now = datetime.now(UTC)
        session.add(
            AgentTrace(
                trace_id=trace_id,
                agent="tutor",
                started_at=now,
                ended_at=now,
                duration_ms=0,
                status="ok",
                llm_rounds=0,
                tool_calls=0,
                input_tokens=0,
                output_tokens=0,
                cache_read_tokens=0,
                cost_usd_est=0,
                guard_flags=[],
                kc_codes=[],
                answer_seeking_blocked=False,
                escalated=False,
                truncated=False,
            )
        )
        session.flush()
        for parent, kind, content in (
            (uuid4(), "answer", {"text": "missing parent"}),
            (trace_id, "unknown", {"text": "invalid kind"}),
            (trace_id, "answer", {"text": "x" * 32768}),
        ):
            with pytest.raises(IntegrityError), session.begin_nested():
                session.add(
                    AgentTracePayload(trace_id=parent, kind=kind, payload=content)
                )
                session.flush()


@pytest.mark.db
def test_draft_migration(migrated, revisions, pg_connection, migrate_scratch):
    draft_revision = revisions.get_revision("20261218_11")
    assert draft_revision.down_revision == "20261218_10"
    migration = draft_revision.module
    migrate_scratch(pg_connection, migration.downgrade)

    trace = tracing.Trace("tutor")
    record = audit.TurnAudit(None, "", trace, capture_content=True)
    record.protect_content = False
    record.payload("answer", {"text": "Câu trả lời cuối."})
    trace.finish()
    draft = AgentTracePayload(
        trace_id=trace.trace_id,
        kind="draft",
        payload={"round": 1, "rules": ["lesson_link"], "text": "lesson:40#unmapped"},
    )
    with Session(pg_connection) as session, session.begin():
        assert record.persist_trace(session)
        with pytest.raises(IntegrityError), session.begin_nested():
            session.add(draft)
            session.flush()

    migrate_scratch(pg_connection, migration.upgrade)
    with Session(pg_connection) as session, session.begin():
        session.add(draft)
        session.flush()
        assert session.scalars(
            select(AgentTracePayload.kind).order_by(AgentTracePayload.id)
        ).all() == ["answer", "draft"]

    migrate_scratch(pg_connection, migration.downgrade)
    with Session(pg_connection) as session:
        assert session.scalars(select(AgentTracePayload.kind)).all() == ["answer"]
