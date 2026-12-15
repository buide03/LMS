"""Create analytics checkpoints, report memory, and email outbox."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261215_08"
down_revision = "20261215_07"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "analytics_run",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("courseid", sa.BigInteger(), nullable=False),
        sa.Column("run_date", sa.Date(), nullable=False),
        sa.Column("run_type", sa.Text(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("student_id", sa.BigInteger(), nullable=True),
        sa.Column("days", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "courseid", "run_date", "run_type", name="uq_analytics_run_scope"
        ),
        schema="aitutor",
    )
    op.create_table(
        "analytics_run_step",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("step_no", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "output_ref",
            postgresql.JSONB(none_as_null=True),
            nullable=True,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"], ["aitutor.analytics_run.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("run_id", "step_no"),
        schema="aitutor",
    )
    op.create_table(
        "alert_history",
        sa.Column("alert_key", sa.Text(), nullable=False),
        sa.Column("userid", sa.BigInteger(), nullable=False),
        sa.Column("courseid", sa.BigInteger(), nullable=False),
        sa.Column("rule_id", sa.Text(), nullable=False),
        sa.Column("severity", sa.Text(), nullable=False),
        sa.Column("metrics_used", postgresql.JSONB(), nullable=False),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_notified", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.Text(), server_default="open", nullable=False),
        sa.Column("teacher_feedback", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("alert_key"),
        schema="aitutor",
    )
    op.create_index(
        op.f("ix_aitutor_alert_history_courseid"),
        "alert_history",
        ["courseid"],
        unique=False,
        schema="aitutor",
    )
    op.create_table(
        "notification_outbox",
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("teacher_id", sa.BigInteger(), nullable=False),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("alert_key", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.Text(), server_default="queued", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"], ["aitutor.analytics_run.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("idempotency_key"),
        sa.UniqueConstraint(
            "run_id", "teacher_id", "channel", "alert_key", name="uq_outbox_scope"
        ),
        schema="aitutor",
    )
    op.create_index(
        "ix_outbox_status_due",
        "notification_outbox",
        ["status", "next_attempt_at"],
        unique=False,
        schema="aitutor",
    )
    op.create_index(
        "ix_outbox_teacher_sent",
        "notification_outbox",
        ["teacher_id", "sent_at"],
        unique=False,
        schema="aitutor",
    )
    op.create_table(
        "report_archive",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("courseid", sa.BigInteger(), nullable=False),
        sa.Column("report_json", postgresql.JSONB(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"], ["aitutor.analytics_run.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("run_id"),
        schema="aitutor",
    )
    op.create_index(
        op.f("ix_aitutor_report_archive_courseid"),
        "report_archive",
        ["courseid"],
        unique=False,
        schema="aitutor",
    )
    op.create_table(
        "teacher_preferences",
        sa.Column("teacher_id", sa.BigInteger(), nullable=False),
        sa.Column("courseid", sa.BigInteger(), nullable=False),
        sa.Column(
            "channels",
            postgresql.JSONB(),
            server_default='["email"]',
            nullable=False,
        ),
        sa.Column("digest_time", sa.Text(), nullable=True),
        sa.Column(
            "quiet_hours",
            postgresql.JSONB(none_as_null=True),
            nullable=True,
        ),
        sa.Column("max_per_day", sa.Integer(), server_default="5", nullable=False),
        sa.Column(
            "rule_overrides",
            postgresql.JSONB(),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "muted_rules",
            postgresql.JSONB(),
            server_default="[]",
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("teacher_id", "courseid"),
        schema="aitutor",
    )
    op.create_table(
        "run_pseudonym",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("userid", sa.BigInteger(), nullable=False),
        sa.Column("student_ref", sa.Text(), nullable=False),
        sa.Column("fullname", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"], ["aitutor.analytics_run.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("run_id", "userid"),
        sa.UniqueConstraint("run_id", "student_ref", name="uq_run_student_ref"),
        schema="aitutor",
    )
    op.create_table(
        "metric_snapshot",
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("userid", sa.BigInteger(), nullable=False),
        sa.Column("courseid", sa.BigInteger(), nullable=False),
        sa.Column("run_type", sa.Text(), nullable=False),
        sa.Column("metric_key", sa.Text(), nullable=False),
        sa.Column("kc_code", sa.Text(), nullable=True),
        sa.Column("value", sa.Double(), nullable=False),
        sa.PrimaryKeyConstraint("date", "userid", "courseid", "run_type", "metric_key"),
        schema="aitutor",
    )
    op.create_table(
        "intervention_log",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("courseid", sa.BigInteger(), nullable=False),
        sa.Column("teacher_id", sa.BigInteger(), nullable=False),
        sa.Column("userid", sa.BigInteger(), nullable=False),
        sa.Column("alert_key", sa.Text(), nullable=True),
        sa.Column("action_type", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("outcome_7d", sa.Double(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        schema="aitutor",
    )
    op.create_index(
        op.f("ix_aitutor_intervention_log_courseid"),
        "intervention_log",
        ["courseid"],
        unique=False,
        schema="aitutor",
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_aitutor_intervention_log_courseid"),
        table_name="intervention_log",
        schema="aitutor",
    )
    op.drop_table("intervention_log", schema="aitutor")
    op.drop_table("metric_snapshot", schema="aitutor")
    op.drop_table("run_pseudonym", schema="aitutor")
    op.drop_table("teacher_preferences", schema="aitutor")
    op.drop_index(
        op.f("ix_aitutor_report_archive_courseid"),
        table_name="report_archive",
        schema="aitutor",
    )
    op.drop_table("report_archive", schema="aitutor")
    op.drop_index(
        "ix_outbox_teacher_sent", table_name="notification_outbox", schema="aitutor"
    )
    op.drop_index(
        "ix_outbox_status_due", table_name="notification_outbox", schema="aitutor"
    )
    op.drop_table("notification_outbox", schema="aitutor")
    op.drop_index(
        op.f("ix_aitutor_alert_history_courseid"),
        table_name="alert_history",
        schema="aitutor",
    )
    op.drop_table("alert_history", schema="aitutor")
    op.drop_table("analytics_run_step", schema="aitutor")
    op.drop_table("analytics_run", schema="aitutor")
