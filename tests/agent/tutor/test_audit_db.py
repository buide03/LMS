"""Exercise the Tutor audit migration and writes in an isolated PostgreSQL schema."""

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from lms.agent.tutor import audit
from lms.agent.tutor.auth import Claims
from lms.core.models import ChatMessage, GuardEvent, ToolCallLog


@pytest.mark.db
def test_tutor_audit_migration_up_down(
    monkeypatch, pg_connection, pg_schema, revisions, migrate_scratch
):
    head = revisions.get_revision("20261209_04")
    assert head.down_revision == "20261208_03"

    conn = pg_connection
    scratch = pg_schema
    migrate_scratch(conn, head.module.upgrade)
    schema = inspect(conn)
    tables = {"chat_message", "tool_call_log", "guard_event"}
    assert set(schema.get_table_names(schema=scratch)) == tables
    for table in tables:
        assert [
            idx["column_names"] for idx in schema.get_indexes(table, schema=scratch)
        ] == [["session_id"]]

    usage_revision = revisions.get_revision("20261208_01").module
    tracing_revision = revisions.get_revision("20261214_05").module
    migrate_scratch(conn, usage_revision.upgrade, tracing_revision.upgrade)
    monkeypatch.setattr(audit, "get_session", lambda: Session(conn))
    claims = Claims(sub="42", courseid=12, cmid=40, role="student", exp=1, jti="test")
    record = audit.TurnAudit(claims, "fake")
    record.chat("user", "Liên hệ em@example.invalid", ["pii_redacted"])
    record.tool("get_lesson_section", {"cmid": 40}, "NOT_FOUND", 3)
    record.guard("G2", "wellbeing", "redirect", confidence=1.0)
    record.persist()
    with Session(conn) as session:
        message = session.scalars(select(ChatMessage)).one()
        tool = session.scalars(select(ToolCallLog)).one()
        guard = session.scalars(select(GuardEvent)).one()
        assert message.session_id == tool.session_id == guard.session_id
        assert message.content == "Liên hệ [đã ẩn email]"
        assert tool.input_json == {"cmid": 40} and tool.error_code == "NOT_FOUND"
        assert guard.details["userid"] == 42 and guard.rule == "wellbeing"

    migrate_scratch(
        conn,
        tracing_revision.downgrade,
        usage_revision.downgrade,
        head.module.downgrade,
    )
    schema.clear_cache()
    assert schema.get_table_names(schema=scratch) == []
