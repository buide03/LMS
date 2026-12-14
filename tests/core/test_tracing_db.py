"""Run the tracing migration and viewer against an isolated PostgreSQL schema."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema
from typer.testing import CliRunner

from lms.agent import cli
from lms.agent.tutor import audit
from lms.agent.tutor.auth import Claims
from lms.core import tracing
from lms.core.config import get_settings
from lms.core.db import SCHEMA
from lms.core.llm import usage
from lms.core.llm.errors import FailureUsage
from lms.core.llm.types import Usage
from lms.core.models import AgentSpan, AgentTrace, ChatMessage, LLMUsage


@pytest.mark.db
def test_migration_correlation_daily_view_and_prune(monkeypatch):
    revisions = ScriptDirectory.from_config(Config("alembic.ini"))
    migration = revisions.get_revision("20261214_05")
    assert migration.down_revision == "20261209_04"
    engine = create_engine(
        get_settings().sqlalchemy_url, connect_args={"connect_timeout": 2}
    )
    try:
        try:
            conn = engine.connect()
        except OperationalError:
            pytest.skip("PostgreSQL không khả dụng.")
        scratch = f"test_trace_{uuid4().hex}"
        with conn, conn.begin() as transaction:
            conn.execute(CreateSchema(scratch))
            conn.execution_options(schema_translate_map={SCHEMA: scratch})
            schema = inspect(conn)
            with Operations.context(MigrationContext.configure(conn)):
                for revision in (
                    "20261208_01",
                    "20261208_02",
                    "20261208_03",
                    "20261209_04",
                ):
                    revisions.get_revision(revision).module.upgrade()
                conn.execute(
                    text(
                        f"INSERT INTO {scratch}.chat_message (session_id, role, content, guard_flags) "
                        "VALUES ('legacy', 'user', 'legacy', '[]')"
                    )
                )
                migration.module.upgrade()
                memory_revision = revisions.get_revision("20261214_06").module
                memory_revision.upgrade()
                for table in (
                    "chat_message",
                    "tool_call_log",
                    "guard_event",
                    "llm_usage",
                ):
                    assert ["trace_id"] in [
                        index["column_names"]
                        for index in schema.get_indexes(table, schema=scratch)
                    ]
                assert schema.get_view_names(schema=scratch) == [
                    "v_student_tutor_daily"
                ]
                for module in (audit, usage, cli):
                    monkeypatch.setattr(module, "get_session", lambda: Session(conn))

                claims = Claims(
                    sub="42", courseid=12, cmid=40, role="student", exp=1, jti="test"
                )
                now = datetime.now(UTC)
                private = "Bài làm của learner@example.invalid"
                expected_day = (now + timedelta(hours=7)).date()
                trace_ids = []
                for offset in (1, 0, 100):
                    with tracing.trace_context():
                        trace = tracing.start_trace(
                            "tutor", mode="exercise", hint_level=2
                        )
                        trace.started_at = now - timedelta(
                            days=offset if offset == 100 else 0
                        )
                        record = audit.TurnAudit(claims, "same-session", trace)
                        record.chat("user", private, [])
                        with (
                            tracing.span(
                                "rag.retrieve",
                                returned=[
                                    {
                                        "chunk_id": 5,
                                        "lesson_id": "L1",
                                        "content_md": private,
                                    }
                                ],
                            ),
                            tracing.span("rag.embed", model_loaded=False),
                        ):
                            pass
                        with tracing.span("llm.call", task="tutor_explain"):
                            usage.record_usage(
                                "tutor_explain",
                                FailureUsage(
                                    "anthropic",
                                    "configured",
                                    uuid4().hex,
                                    "end_turn",
                                    Usage(input_tokens=10),
                                ),
                                None,
                            )
                        trace.add_kcs(["KC_B", "KC_A"] if offset else ["KC_A", "KC_C"])
                        if offset == 1:
                            record.guard("G2", "off_topic", "redirect")
                            record.tool(
                                "get_attempt_detail",
                                {},
                                "ANSWER_HIDDEN_ATTEMPT_IN_PROGRESS",
                                5,
                            )
                            record.tool("escalate_to_teacher", {}, None, 1)
                        trace.finish()
                        trace.fields["duration_ms"] = 20 if offset == 1 else 100
                        record.persist()
                        record.persist()
                        trace_ids.append(trace.trace_id)

                with Session(conn) as session:
                    assert (
                        session.scalar(select(func.count()).select_from(AgentTrace))
                        == 3
                    )
                    assert (
                        session.scalar(select(func.count()).select_from(ChatMessage))
                        == 4
                    )
                    assert (
                        session.scalar(
                            select(ChatMessage.trace_id).where(
                                ChatMessage.session_id == "legacy"
                            )
                        )
                        is None
                    )
                    assert set(session.scalars(select(LLMUsage.trace_id))) == set(
                        trace_ids
                    )
                    steps = session.scalars(select(AgentSpan)).all()
                    assert all(private not in str(step.attrs) for step in steps)
                    assert all(
                        step.attrs_dropped == 1
                        for step in steps
                        if step.name == "rag.retrieve"
                    )
                    row = (
                        session.execute(
                            text(
                                f"SELECT * FROM {scratch}.v_student_tutor_daily WHERE day = :day"
                            ),
                            {"day": expected_day},
                        )
                        .mappings()
                        .one()
                    )
                    assert (
                        row["userid"],
                        row["courseid"],
                        row["sessions"],
                        row["turns"],
                    ) == (42, 12, 1, 2)
                    assert row["kc_codes"] == ["KC_A", "KC_B", "KC_C"]
                    assert (
                        row["answer_seeking_blocked"],
                        row["escalations"],
                        row["off_topic_turns"],
                    ) == (1, 1, 1)
                    assert row["p95_duration_ms"] == pytest.approx(96)
                    assert row["cost_usd_est"] == Decimal("0.000080")

                def run(*args):
                    result = CliRunner().invoke(cli.app, ["trace", *args])
                    assert result.exit_code == 0, (result.output, result.exception)
                    return result.output

                listing = run("list", "--cmid", "40")
                assert str(trace_ids[0]) in listing and str(trace_ids[2]) not in listing
                assert "rag.embed" in run("show", str(trace_ids[0]))
                assert "learner@example.invalid" not in run(
                    "show", str(trace_ids[0]), "--with-chat"
                )
                assert "cold_starts=2" in run("stats")
                assert "would_delete=1" in run("prune", "--dry-run")
                assert "deleted=1" in run("prune")
                assert "deleted=0" in run("prune")
                with Session(conn) as session:
                    assert not list(
                        session.scalars(
                            select(AgentSpan).where(AgentSpan.trace_id == trace_ids[2])
                        )
                    )
                    assert (
                        session.scalar(
                            select(LLMUsage.id).where(LLMUsage.trace_id == trace_ids[2])
                        )
                        is not None
                    )

                memory_revision.downgrade()
                migration.module.downgrade()
                schema.clear_cache()
                assert schema.get_view_names(schema=scratch) == []
                assert "agent_trace" not in schema.get_table_names(schema=scratch)
                assert "agent_span" not in schema.get_table_names(schema=scratch)
                for table in (
                    "chat_message",
                    "tool_call_log",
                    "guard_event",
                    "llm_usage",
                ):
                    assert "trace_id" not in {
                        col["name"] for col in schema.get_columns(table, schema=scratch)
                    }
                migration.module.upgrade()
                assert (
                    conn.scalar(text(f"SELECT count(*) FROM {scratch}.chat_message"))
                    == 4
                )
                transaction.rollback()
    finally:
        engine.dispose()
