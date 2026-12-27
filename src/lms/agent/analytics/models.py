"""Persistent checkpoints, report memory, and notification records."""

from datetime import date as calendar_date
from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from lms.core.db import Base


class AnalyticsRun(Base):
    __tablename__ = "analytics_run"
    __table_args__ = (
        UniqueConstraint(
            "courseid", "run_date", "run_type", name="uq_analytics_run_scope"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    courseid: Mapped[int] = mapped_column(BigInteger)
    run_date: Mapped[calendar_date]
    run_type: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(Text)
    student_id: Mapped[int | None] = mapped_column(BigInteger)
    days: Mapped[int]
    status: Mapped[str] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)


class AnalyticsRunStep(Base):
    __tablename__ = "analytics_run_step"

    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("aitutor.analytics_run.id", ondelete="CASCADE"), primary_key=True
    )
    step_no: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    output_ref: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    error: Mapped[str | None] = mapped_column(Text)


class RunPseudonym(Base):
    __tablename__ = "run_pseudonym"
    __table_args__ = (
        UniqueConstraint("run_id", "student_ref", name="uq_run_student_ref"),
    )

    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("aitutor.analytics_run.id", ondelete="CASCADE"), primary_key=True
    )
    userid: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    student_ref: Mapped[str] = mapped_column(Text)
    fullname: Mapped[str] = mapped_column(Text)


class TeacherPreferences(Base):
    __tablename__ = "teacher_preferences"

    teacher_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    courseid: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    channels: Mapped[list] = mapped_column(JSONB, server_default='["email"]')
    digest_time: Mapped[str | None] = mapped_column(Text)
    quiet_hours: Mapped[list | None] = mapped_column(JSONB(none_as_null=True))
    max_per_day: Mapped[int] = mapped_column(server_default="5")
    rule_overrides: Mapped[dict] = mapped_column(JSONB, server_default="{}")
    muted_rules: Mapped[list] = mapped_column(JSONB, server_default="[]")


class AlertHistory(Base):
    __tablename__ = "alert_history"

    alert_key: Mapped[str] = mapped_column(Text, primary_key=True)
    userid: Mapped[int] = mapped_column(BigInteger)
    courseid: Mapped[int] = mapped_column(BigInteger, index=True)
    rule_id: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(Text)
    metrics_used: Mapped[dict] = mapped_column(JSONB)
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_notified: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, server_default="open")
    teacher_feedback: Mapped[str | None] = mapped_column(Text)


class NotificationOutbox(Base):
    __tablename__ = "notification_outbox"
    __table_args__ = (
        UniqueConstraint(
            "run_id", "teacher_id", "channel", "alert_key", name="uq_outbox_scope"
        ),
        Index("ix_outbox_teacher_sent", "teacher_id", "sent_at"),
        Index("ix_outbox_status_due", "status", "next_attempt_at"),
    )

    idempotency_key: Mapped[str] = mapped_column(Text, primary_key=True)
    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("aitutor.analytics_run.id", ondelete="CASCADE")
    )
    teacher_id: Mapped[int] = mapped_column(BigInteger)
    channel: Mapped[str] = mapped_column(Text)
    alert_key: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text, server_default="queued")
    attempts: Mapped[int] = mapped_column(server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReportArchive(Base):
    __tablename__ = "report_archive"

    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("aitutor.analytics_run.id", ondelete="CASCADE"), primary_key=True
    )
    courseid: Mapped[int] = mapped_column(BigInteger, index=True)
    report_json: Mapped[dict] = mapped_column(JSONB)
    summary: Mapped[str] = mapped_column(Text)


class MetricSnapshot(Base):
    __tablename__ = "metric_snapshot"

    date: Mapped[calendar_date] = mapped_column(primary_key=True)
    userid: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    courseid: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_type: Mapped[str] = mapped_column(Text, primary_key=True)
    metric_key: Mapped[str] = mapped_column(Text, primary_key=True)
    kc_code: Mapped[str | None] = mapped_column(Text)
    value: Mapped[float]


class InterventionLog(Base):
    __tablename__ = "intervention_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    courseid: Mapped[int] = mapped_column(BigInteger, index=True)
    teacher_id: Mapped[int] = mapped_column(BigInteger)
    userid: Mapped[int] = mapped_column(BigInteger)
    alert_key: Mapped[str | None] = mapped_column(Text)
    action_type: Mapped[str] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    outcome_7d: Mapped[float | None]
