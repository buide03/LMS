"""PostgreSQL tests for the migration and real memory and mastery queries."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema

from lms.agent.memory import consolidator, mastery, profile, validator, writer
from lms.agent.memory.models import StudentMemory
from lms.agent.tutor import audit
from lms.agent.tutor.auth import Claims
from lms.core import tracing
from lms.core.config import get_settings
from lms.core.db import SCHEMA

pytestmark = pytest.mark.db


def test_migration_and_session_mastery_and_semantic_writes(monkeypatch):
    revisions = ScriptDirectory.from_config(Config("alembic.ini"))
    memory = revisions.get_revision("20261214_06")
    assert memory.down_revision == "20261214_05"
    schema = f"test_memory_{uuid4().hex}"
    engine = create_engine(
        get_settings().sqlalchemy_url, connect_args={"connect_timeout": 2}
    )
    try:
        try:
            connection = engine.connect()
        except OperationalError:
            pytest.skip("PostgreSQL không khả dụng.")
        with connection, connection.begin() as outer:
            connection.execute(CreateSchema(schema))
            connection.execution_options(schema_translate_map={SCHEMA: schema})
            with Operations.context(MigrationContext.configure(connection)):
                for revision in reversed(list(revisions.walk_revisions())):
                    revision.module.upgrade()

                def db_session():
                    return Session(connection, join_transaction_mode="create_savepoint")

                for module in (audit, writer, profile, consolidator):
                    monkeypatch.setattr(module, "get_session", db_session)
                monkeypatch.setattr(
                    writer, "indexed_course_codes", lambda *_: {"KC.GCD"}
                )
                older = datetime.now(UTC) - timedelta(minutes=25)
                claims = Claims(
                    sub="42",
                    courseid=12,
                    cmid=390,
                    role="student",
                    exp=1,
                    jti="fixture",
                )
                with tracing.trace_context():
                    trace = tracing.start_trace("tutor", turn_no=1)
                    trace.started_at = older
                    trace.finish()
                    trace.ended_at = older + timedelta(seconds=20)
                    turn = audit.TurnAudit(claims, "fixture", trace)
                    turn.bind_session("old-session", memory=True)
                    turn.chat(
                        "user", "Mình vẫn hay nhầm với bội chung khi tìm ƯCLN.", []
                    )
                    turn.guard("G2", "off_topic", "redirect")
                    turn.persist()

                first = [1.0, *([0.0] * 1023)]
                near = [0.99, 0.04, *([0.0] * 1022)]
                monkeypatch.setattr(
                    validator,
                    "_EMBEDDER",
                    Mock(embed=Mock(side_effect=[[first], [first], [near], [first]])),
                )
                misconception = "Nhầm bội chung với ước chung khi tìm ƯCLN"
                evidence = "Mình vẫn hay nhầm với bội chung khi tìm ƯCLN."
                parse = Mock(
                    return_value=writer.SessionOutput(
                        summary="Học sinh hỏi về ƯCLN.",
                        topics=[
                            writer.Topic(
                                kc_code="KC.GCD",
                                asked_about="Phân biệt ước chung và bội chung",
                                understanding="not_yet",
                            )
                        ],
                        needs_teacher_attention=writer.TeacherAttention(
                            flag=False, reason_code="none"
                        ),
                        proposed_memories=[
                            validator.MemoryInput(
                                type="misconception",
                                kc_code="KC.GCD",
                                content=misconception,
                                evidence=evidence,
                                confidence="high",
                            )
                        ],
                    )
                )
                monkeypatch.setattr(writer.llm, "parse", parse)
                assert writer.flush_sessions(Path(".")) == 1
                assert writer.flush_sessions(Path(".")) == 0
                assert writer.flush_sessions(Path("."), scope=(43, 12)) == 0
                next_profile = profile.load_profile(42, 12, ["KC.GCD"], "7")
                assert next_profile.startswith("<student_profile>")
                assert f'"misconception":["{misconception}"]' in next_profile
                assert '"understanding":"not_yet"' in next_profile
                assert misconception not in profile.load_profile(
                    43, 12, ["KC.GCD"], "7"
                )
                parse.assert_called_once()

                proposal = validator.MemoryInput(
                    type="misconception",
                    kc_code="KC.1",
                    content="Nhầm tử số.",
                    evidence="Áp dụng sai trong hai bài luyện tập.",
                    confidence="high",
                )
                with db_session() as db, db.begin():
                    stored = db.scalars(select(StudentMemory)).one()
                    assert (stored.userid, stored.courseid, stored.kc_code) == (
                        42,
                        12,
                        "KC.GCD",
                    )
                    assert (stored.status, stored.content, stored.evidence) == (
                        "open",
                        misconception,
                        evidence,
                    )
                    memory_id, _ = validator.save_memory(
                        db, 42, 12, proposal, {"KC.1"}, now=older
                    )
                    assert validator.save_memory(
                        db,
                        42,
                        12,
                        proposal.model_copy(update={"content": "Lẫn lộn tử số."}),
                        {"KC.1"},
                        now=older + timedelta(seconds=1),
                    ) == (memory_id, True)
                    assert (
                        validator.save_memory(
                            db, 42, 13, proposal, {"KC.1"}, now=older
                        )[1]
                        is False
                    )
                    assert (
                        db.scalar(
                            select(StudentMemory.last_seen_at).where(
                                StudentMemory.id == memory_id
                            )
                        )
                        > older
                    )

                    def quiz(attempt_id, submitted_at, correct):
                        return mastery.QuizAttempt(
                            attempt_id=attempt_id,
                            userid=42,
                            courseid=12,
                            submitted_at=submitted_at,
                            questions=[
                                mastery.QuestionOutcome(
                                    slot=1, kc_codes=["KC.1", "KC.1"], correct=correct
                                )
                            ],
                        )

                    later = quiz(2, older, False)
                    assert mastery.record_attempt(db, later)
                    assert not mastery.record_attempt(db, later)
                    assert mastery.record_attempt(
                        db, quiz(1, older - timedelta(days=10), True)
                    )
                    (item,) = mastery.read_mastery(db, 42, 12, ["KC.1"])
                    assert item["attempts"] == 2 and item["correct"] == 1
                    assert item["p_mastery"] == pytest.approx(0.455)
                    assert mastery.read_mastery(db, 42, 13, ["KC.1"]) == []

                memory.module.downgrade()
                metadata = inspect(connection)
                assert {
                    "student_memory",
                    "kc_mastery",
                    "tutor_session",
                    "quiz_attempt_result",
                }.isdisjoint(metadata.get_table_names(schema=schema))
                assert "memory_session" not in {
                    col["name"]
                    for col in metadata.get_columns("agent_trace", schema=schema)
                }
                memory.module.upgrade()
                metadata.clear_cache()
                assert "tutor_session" in metadata.get_table_names(schema=schema)
            outer.rollback()
    finally:
        engine.dispose()
