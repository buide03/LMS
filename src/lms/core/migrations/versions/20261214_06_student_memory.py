"""Add course-scoped student memory, mastery, and Tutor session summaries."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from lms.agent.rag.models import Vector

revision = "20261214_06"
down_revision = "20261214_05"
branch_labels = None
depends_on = None

_SCHEMA = "aitutor"


def upgrade() -> None:
    op.add_column("agent_trace", sa.Column("lesson_id", sa.Text()), schema=_SCHEMA)
    op.add_column(
        "agent_trace", sa.Column("memory_session", sa.Boolean()), schema=_SCHEMA
    )
    op.create_table(
        "student_memory",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("userid", sa.BigInteger(), nullable=False),
        sa.Column("courseid", sa.BigInteger(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("kc_code", sa.Text()),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("embedding", Vector(1024), nullable=False),
        schema=_SCHEMA,
    )
    op.create_index(
        "ix_student_memory_scope",
        "student_memory",
        ["userid", "courseid", "last_seen_at"],
        schema=_SCHEMA,
    )
    op.create_table(
        "kc_mastery",
        sa.Column("userid", sa.BigInteger(), primary_key=True),
        sa.Column("courseid", sa.BigInteger(), primary_key=True),
        sa.Column("kc_code", sa.Text(), primary_key=True),
        sa.Column("p_mastery", sa.Float(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("correct", sa.Integer(), nullable=False),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("trend_7d", sa.Float(), nullable=False),
        schema=_SCHEMA,
    )
    op.create_table(
        "quiz_attempt_result",
        sa.Column("courseid", sa.BigInteger(), primary_key=True),
        sa.Column("attempt_id", sa.BigInteger(), primary_key=True),
        sa.Column("userid", sa.BigInteger(), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("questions", JSONB(), nullable=False),
        schema=_SCHEMA,
    )
    op.create_index(
        "ix_quiz_attempt_result_scope",
        "quiz_attempt_result",
        ["userid", "courseid", "submitted_at"],
        schema=_SCHEMA,
    )
    op.create_table(
        "tutor_session",
        sa.Column("session_id", sa.Text(), primary_key=True),
        sa.Column("userid", sa.BigInteger(), nullable=False),
        sa.Column("courseid", sa.BigInteger(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cmids", ARRAY(sa.BigInteger()), nullable=False),
        sa.Column("lesson_ids", ARRAY(sa.Text()), nullable=False),
        sa.Column("trace_ids", ARRAY(sa.Uuid()), nullable=False),
        sa.Column("turns", sa.Integer(), nullable=False),
        sa.Column("duration_s", sa.Integer(), nullable=False),
        sa.Column("max_hint_level", sa.Integer(), nullable=False),
        sa.Column("answer_seeking_blocked", sa.Integer(), nullable=False),
        sa.Column("escalations", sa.Integer(), nullable=False),
        sa.Column("off_topic_turns", sa.Integer(), nullable=False),
        sa.Column("summary", sa.Text()),
        sa.Column("topics", JSONB(), nullable=False),
        sa.Column("needs_teacher_attention", JSONB()),
        sa.Column("writer_status", sa.Text(), nullable=False),
        schema=_SCHEMA,
    )
    op.create_index(
        "ix_tutor_session_scope",
        "tutor_session",
        ["userid", "courseid", "ended_at"],
        schema=_SCHEMA,
    )


def downgrade() -> None:
    for table in (
        "tutor_session",
        "quiz_attempt_result",
        "kc_mastery",
        "student_memory",
    ):
        op.drop_table(table, schema=_SCHEMA)
    op.drop_column("agent_trace", "lesson_id", schema=_SCHEMA)
    op.drop_column("agent_trace", "memory_session", schema=_SCHEMA)
