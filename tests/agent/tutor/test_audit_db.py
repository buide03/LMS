"""Exercise the Tutor audit migration and writes in an isolated PostgreSQL schema."""

from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from lms.agent.tutor import audit
from lms.agent.tutor.auth import Claims
from lms.core.config import get_settings
from lms.core.db import SCHEMA
from lms.core.models import ChatMessage, GuardEvent, ToolCallLog


@pytest.mark.db
def test_tutor_audit_migration_up_down(monkeypatch):
    project = Path(__file__).resolve().parents[3]
    cfg = Config(str(project / "alembic.ini"))
    cfg.set_main_option("script_location", str(project / "src/lms/core/migrations"))
    revisions = ScriptDirectory.from_config(cfg)
    head = revisions.get_revision("20261209_04")
    assert head.down_revision == "20261208_03"

    engine = create_engine(
        get_settings().sqlalchemy_url, connect_args={"connect_timeout": 2}
    )
    try:
        try:
            conn = engine.connect()
        except OperationalError:
            pytest.skip("PostgreSQL không khả dụng.")
        scratch = f"test_tutor_audit_{uuid4().hex}"
        with conn, conn.begin():
            conn.execute(CreateSchema(scratch))
            conn.execution_options(schema_translate_map={SCHEMA: scratch})
            migration = MigrationContext.configure(conn)
            with Operations.context(migration):
                head.module.upgrade()
                schema = inspect(conn)
                tables = {"chat_message", "tool_call_log", "guard_event"}
                assert set(schema.get_table_names(schema=scratch)) == tables
                for table in tables:
                    assert [
                        idx["column_names"]
                        for idx in schema.get_indexes(table, schema=scratch)
                    ] == [["session_id"]]

                revisions.get_revision("20261208_01").module.upgrade()
                tracing_revision = revisions.get_revision("20261214_05").module
                tracing_revision.upgrade()
                monkeypatch.setattr(audit, "get_session", lambda: Session(conn))
                claims = Claims(
                    sub="42", courseid=12, cmid=40, role="student", exp=1, jti="test"
                )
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
                    assert (
                        tool.input_json == {"cmid": 40}
                        and tool.error_code == "NOT_FOUND"
                    )
                    assert guard.details["userid"] == 42 and guard.rule == "wellbeing"

                tracing_revision.downgrade()
                revisions.get_revision("20261208_01").module.downgrade()
                head.module.downgrade()
                schema.clear_cache()
                assert schema.get_table_names(schema=scratch) == []
            conn.execute(DropSchema(scratch))
    finally:
        engine.dispose()
