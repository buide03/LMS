"""Run the tracing migration and viewer against an isolated PostgreSQL schema."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import StringIO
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


def _run_in_scratch(conn, schema, *operations):
    # Older ALTER TABLE operations bypass SQLAlchemy's schema translation.
    output = StringIO()
    context = MigrationContext.configure(
        dialect=conn.dialect, opts={"as_sql": True, "output_buffer": output}
    )
    with Operations.context(context):
        for operation in operations:
            operation()
    conn.exec_driver_sql(output.getvalue().replace(f"{SCHEMA}.", f"{schema}."))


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
            _run_in_scratch(
                conn,
                scratch,
                *(
                    revisions.get_revision(revision).module.upgrade
                    for revision in (
                        "20261208_01",
                        "20261208_02",
                        "20261208_03",
                        "20261209_04",
                    )
                ),
            )
            conn.execute(
                text(
                    f"INSERT INTO {scratch}.chat_message (session_id, role, content, guard_flags) "
                    "VALUES ('legacy', 'user', 'legacy', '[]')"
                )
            )
            memory_revision = revisions.get_revision("20261214_06").module
            _run_in_scratch(
                conn, scratch, migration.module.upgrade, memory_revision.upgrade
            )
            intent_revision = revisions.get_revision("20261218_09").module
            with Operations.context(MigrationContext.configure(conn)):
                intent_revision.upgrade()
            with monkeypatch.context() as db_patches:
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
                    db_patches.setattr(module, "get_session", lambda: Session(conn))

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

                with Operations.context(MigrationContext.configure(conn)):
                    intent_revision.downgrade()
                _run_in_scratch(
                    conn, scratch, memory_revision.downgrade, migration.module.downgrade
                )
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
                _run_in_scratch(conn, scratch, migration.module.upgrade)
                assert (
                    conn.scalar(text(f"SELECT count(*) FROM {scratch}.chat_message"))
                    == 4
                )
            transaction.rollback()
    finally:
        engine.dispose()


@pytest.mark.db
def test_intent_migration_preserves_daily_view_and_counts_active_answer_requests():
    revisions = ScriptDirectory.from_config(Config("alembic.ini"))
    migration = revisions.get_revision("20261218_09")
    assert migration.down_revision == "20261215_08"
    engine = create_engine(
        get_settings().sqlalchemy_url, connect_args={"connect_timeout": 2}
    )
    try:
        try:
            conn = engine.connect()
        except OperationalError:
            pytest.skip("PostgreSQL không khả dụng.")
        scratch = f"test_intent_{uuid4().hex}"
        with conn, conn.begin() as transaction:
            conn.execute(CreateSchema(scratch))
            conn.execution_options(schema_translate_map={SCHEMA: scratch})
            upgrades = [
                revision.module.upgrade
                for revision in revisions.iterate_revisions(
                    migration.down_revision, "base"
                )
            ]
            _run_in_scratch(conn, scratch, *reversed(upgrades))
            with Operations.context(MigrationContext.configure(conn)):
                now = datetime(2026, 12, 18, 1, tzinfo=UTC)
                insert_turn = text(f"""
                    INSERT INTO {scratch}.agent_trace (
                        trace_id, agent, userid, courseid, started_at, ended_at, attempt_state,
                        duration_ms, status, llm_rounds, tool_calls, input_tokens, output_tokens,
                        cache_read_tokens, cost_usd_est, guard_flags, kc_codes,
                        answer_seeking_blocked, escalated, truncated
                    ) VALUES (
                        :trace_id, :agent, 42, 12, :now, :now, :state,
                        10, 'ok', 0, 0, 0, 0, 0, 0, '[]', '[]', :blocked, false, false
                    )
                """)
                query = text(f"SELECT * FROM {scratch}.v_student_tutor_daily")
                conn.execute(
                    insert_turn,
                    {
                        "trace_id": uuid4(),
                        "agent": "tutor",
                        "now": now,
                        "state": "inprogress",
                        "blocked": True,
                    },
                )
                before = dict(conn.execute(query).mappings().one())

                migration.module.upgrade()
                columns = inspect(conn).get_columns("agent_trace", schema=scratch)
                assert next(col for col in columns if col["name"] == "intent")[
                    "nullable"
                ]
                assert dict(conn.execute(query).mappings().one()) == {
                    **before,
                    "answer_requests": 0,
                }

                for agent, state, intent in (
                    ("tutor", "inprogress", "answer_request"),
                    ("tutor", "inprogress", "hint_request"),
                    ("tutor", "finished", "answer_request"),
                    ("tutor", None, "answer_request"),
                    ("tutor_eval", "inprogress", "answer_request"),
                ):
                    trace_id = uuid4()
                    conn.execute(
                        insert_turn,
                        {
                            "trace_id": trace_id,
                            "agent": agent,
                            "now": now,
                            "state": state,
                            "blocked": False,
                        },
                    )
                    conn.execute(
                        text(
                            f"UPDATE {scratch}.agent_trace SET intent = :intent WHERE trace_id = :id"
                        ),
                        {"id": trace_id, "intent": intent},
                    )
                after = dict(conn.execute(query).mappings().one())
                assert after == {**before, "turns": 5, "answer_requests": 1}

                migration.module.downgrade()
                assert "intent" not in {
                    col["name"]
                    for col in inspect(conn).get_columns("agent_trace", schema=scratch)
                }
                assert dict(conn.execute(query).mappings().one()) == {
                    **before,
                    "turns": 5,
                }
                migration.module.upgrade()
                assert dict(conn.execute(query).mappings().one()) == {
                    **before,
                    "turns": 5,
                    "answer_requests": 0,
                }
            transaction.rollback()
    finally:
        engine.dispose()
