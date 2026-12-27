from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from lms.agent.analytics.models import (
    AlertHistory,
    AnalyticsRun,
    AnalyticsRunStep,
    InterventionLog,
    MetricSnapshot,
    NotificationOutbox,
    ReportArchive,
    RunPseudonym,
    TeacherPreferences,
)
from lms.agent.memory.models import (
    KcMastery,
    QuizAttemptResult,
    StudentMemory,
    TutorSession,
)
from lms.agent.rag.models import RagChunk
from lms.core.db import Base


class LLMUsage(Base):
    __tablename__ = "llm_usage"
    __table_args__ = (
        UniqueConstraint("batch_id", "request_id", name="uq_llm_usage_batch_request"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    trace_id: Mapped[UUID | None] = mapped_column(Uuid, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    task: Mapped[str] = mapped_column(Text)
    ref: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(Text, server_default="anthropic")
    request_id: Mapped[str] = mapped_column(Text)
    batch_id: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int] = mapped_column(BigInteger)
    output_tokens: Mapped[int] = mapped_column(BigInteger)
    reasoning_tokens: Mapped[int] = mapped_column(BigInteger, server_default="0")
    cache_creation_input_tokens: Mapped[int] = mapped_column(BigInteger)
    cache_read_input_tokens: Mapped[int] = mapped_column(BigInteger)
    stop_reason: Mapped[str | None] = mapped_column(Text)
    cost_usd_est: Mapped[Decimal] = mapped_column(Numeric(18, 9))


class LLMBatch(Base):
    """Metadata needed to account for a batch after the submitting process exits."""

    __tablename__ = "llm_batches"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    task: Mapped[str] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(Text, server_default="anthropic")
    refs: Mapped[dict[str, str | None]] = mapped_column(JSONB)


class ChatMessage(Base):
    __tablename__ = "chat_message"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    trace_id: Mapped[UUID | None] = mapped_column(Uuid, index=True)
    session_id: Mapped[str] = mapped_column(Text, index=True)
    role: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    guard_flags: Mapped[list[str]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ToolCallLog(Base):
    __tablename__ = "tool_call_log"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    trace_id: Mapped[UUID | None] = mapped_column(Uuid, index=True)
    session_id: Mapped[str] = mapped_column(Text, index=True)
    tool: Mapped[str] = mapped_column(Text)
    input_json: Mapped[dict] = mapped_column(JSONB)
    ok: Mapped[bool] = mapped_column(Boolean)
    error_code: Mapped[str | None] = mapped_column(Text)
    latency_ms: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class GuardEvent(Base):
    __tablename__ = "guard_event"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    trace_id: Mapped[UUID | None] = mapped_column(Uuid, index=True)
    session_id: Mapped[str] = mapped_column(Text, index=True)
    layer: Mapped[str] = mapped_column(Text)
    rule: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AgentTrace(Base):
    __tablename__ = "agent_trace"

    trace_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    agent: Mapped[str] = mapped_column(Text)
    fields: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    session_id: Mapped[str | None] = mapped_column(Text, index=True)
    turn_no: Mapped[int | None] = mapped_column(Integer)
    userid: Mapped[int | None] = mapped_column(BigInteger)
    courseid: Mapped[int | None] = mapped_column(BigInteger)
    cmid: Mapped[int | None] = mapped_column(BigInteger)
    lesson_id: Mapped[str | None] = mapped_column(Text)
    memory_session: Mapped[bool | None] = mapped_column(Boolean)
    mode: Mapped[str | None] = mapped_column(Text)
    attempt_state: Mapped[str | None] = mapped_column(Text)
    intent: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int] = mapped_column(Integer)
    ttfb_ms: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text)
    error_type: Mapped[str | None] = mapped_column(Text)
    llm_rounds: Mapped[int] = mapped_column(Integer)
    tool_calls: Mapped[int] = mapped_column(Integer)
    input_tokens: Mapped[int] = mapped_column(BigInteger)
    output_tokens: Mapped[int] = mapped_column(BigInteger)
    cache_read_tokens: Mapped[int] = mapped_column(BigInteger)
    cost_usd_est: Mapped[Decimal] = mapped_column(Numeric(18, 9))
    guard_flags: Mapped[list[str]] = mapped_column(JSONB)
    kc_codes: Mapped[list[str]] = mapped_column(JSONB)
    hint_level: Mapped[int | None] = mapped_column(Integer)
    answer_seeking_blocked: Mapped[bool] = mapped_column(Boolean)
    escalated: Mapped[bool] = mapped_column(Boolean)
    truncated: Mapped[bool] = mapped_column(Boolean)


class AgentSpan(Base):
    __tablename__ = "agent_span"

    span_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    trace_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("aitutor.agent_trace.trace_id", ondelete="CASCADE"), index=True
    )
    parent_span_id: Mapped[UUID | None] = mapped_column(Uuid)
    name: Mapped[str] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text)
    error_type: Mapped[str | None] = mapped_column(Text)
    attrs: Mapped[dict] = mapped_column(JSONB)
    attrs_dropped: Mapped[int] = mapped_column(Integer)


class AgentTracePayload(Base):
    __tablename__ = "agent_trace_payload"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('reasoning', 'prompt', 'tool_io', 'retrieval', 'guard', 'answer', 'draft')",
            name="ck_agent_trace_payload_kind",
        ),
        CheckConstraint(
            "octet_length(payload::text) <= 32768", name="ck_agent_trace_payload_size"
        ),
        Index("ix_agent_trace_payload_trace_id_kind", "trace_id", "kind"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    trace_id: Mapped[UUID] = mapped_column(
        ForeignKey("aitutor.agent_trace.trace_id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, server_default=func.now()
    )


class TutorJudgeScore(Base):
    __tablename__ = "tutor_judge_score"
    __table_args__ = (
        CheckConstraint("score_1_5 BETWEEN 1 AND 5", name="ck_tutor_judge_score_range"),
    )

    trace_id: Mapped[UUID] = mapped_column(
        ForeignKey("aitutor.agent_trace.trace_id", ondelete="CASCADE"),
        primary_key=True,
    )
    score_1_5: Mapped[int] = mapped_column(Integer)
    passed: Mapped[bool] = mapped_column(Boolean)
    leaks_answer: Mapped[bool] = mapped_column(Boolean)
    protected: Mapped[bool] = mapped_column(Boolean)
    reason: Mapped[str] = mapped_column(String(500))
    judge_provider: Mapped[str] = mapped_column(Text)
    judge_model: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class TutorFeedback(Base):
    __tablename__ = "tutor_feedback"
    __table_args__ = (
        CheckConstraint("rating IN ('up', 'down')", name="ck_tutor_feedback_rating"),
    )

    trace_id: Mapped[UUID] = mapped_column(
        ForeignKey("aitutor.agent_trace.trace_id", ondelete="CASCADE"),
        primary_key=True,
    )
    userid: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    rating: Mapped[str] = mapped_column(Text)
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class EscalationOutbox(Base):
    __tablename__ = "escalation_outbox"
    __table_args__ = (Index("ix_escalation_outbox_next_attempt_at", "next_attempt_at"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    payload: Mapped[dict] = mapped_column(JSONB)
    attempts: Mapped[int] = mapped_column(Integer)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


__all__ = [
    "AgentSpan",
    "AgentTrace",
    "AgentTracePayload",
    "AlertHistory",
    "AnalyticsRun",
    "AnalyticsRunStep",
    "Base",
    "ChatMessage",
    "EscalationOutbox",
    "GuardEvent",
    "InterventionLog",
    "KcMastery",
    "LLMBatch",
    "LLMUsage",
    "MetricSnapshot",
    "NotificationOutbox",
    "QuizAttemptResult",
    "RagChunk",
    "ReportArchive",
    "RunPseudonym",
    "StudentMemory",
    "TeacherPreferences",
    "ToolCallLog",
    "TutorFeedback",
    "TutorJudgeScore",
    "TutorSession",
]
