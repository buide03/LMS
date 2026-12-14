"""Database models for Tutor memory and quiz mastery."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, Float, Identity, Index, Text, Uuid
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from lms.agent.rag.models import Vector
from lms.core.db import Base


class StudentMemory(Base):
    __tablename__ = "student_memory"
    __table_args__ = (
        Index("ix_student_memory_scope", "userid", "courseid", "last_seen_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    userid: Mapped[int] = mapped_column(BigInteger)
    courseid: Mapped[int] = mapped_column(BigInteger)
    type: Mapped[str] = mapped_column(Text)
    kc_code: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    evidence: Mapped[str] = mapped_column(Text)
    confidence: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    embedding: Mapped[list[float]] = mapped_column(Vector())


class KcMastery(Base):
    __tablename__ = "kc_mastery"

    userid: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    courseid: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kc_code: Mapped[str] = mapped_column(Text, primary_key=True)
    p_mastery: Mapped[float] = mapped_column(Float)
    attempts: Mapped[int]
    correct: Mapped[int]
    last_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    trend_7d: Mapped[float] = mapped_column(Float)


class QuizAttemptResult(Base):
    __tablename__ = "quiz_attempt_result"
    __table_args__ = (
        Index("ix_quiz_attempt_result_scope", "userid", "courseid", "submitted_at"),
    )

    courseid: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    attempt_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    userid: Mapped[int] = mapped_column(BigInteger)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    questions: Mapped[list[dict]] = mapped_column(JSONB)


class TutorSession(Base):
    __tablename__ = "tutor_session"
    __table_args__ = (
        Index("ix_tutor_session_scope", "userid", "courseid", "ended_at"),
    )

    session_id: Mapped[str] = mapped_column(Text, primary_key=True)
    userid: Mapped[int] = mapped_column(BigInteger)
    courseid: Mapped[int] = mapped_column(BigInteger)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cmids: Mapped[list[int]] = mapped_column(ARRAY(BigInteger))
    lesson_ids: Mapped[list[str]] = mapped_column(ARRAY(Text))
    trace_ids: Mapped[list[UUID]] = mapped_column(ARRAY(Uuid))
    turns: Mapped[int]
    duration_s: Mapped[int]
    max_hint_level: Mapped[int]
    answer_seeking_blocked: Mapped[int]
    escalations: Mapped[int]
    off_topic_turns: Mapped[int]
    summary: Mapped[str | None] = mapped_column(Text)
    topics: Mapped[list[dict]] = mapped_column(JSONB)
    needs_teacher_attention: Mapped[dict | None] = mapped_column(
        JSONB(none_as_null=True)
    )
    writer_status: Mapped[str] = mapped_column(Text)
