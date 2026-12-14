"""Create agent traces, correlation columns, and the daily Tutor view."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "20261214_05"
down_revision = "20261209_04"
branch_labels = None
depends_on = None

_SCHEMA = "aitutor"
_LINKED = ("chat_message", "tool_call_log", "guard_event", "llm_usage")

_DAILY = """
CREATE VIEW aitutor.v_student_tutor_daily AS
WITH turns AS (
    SELECT *, (started_at AT TIME ZONE 'Asia/Ho_Chi_Minh')::date AS day
    FROM aitutor.agent_trace
    WHERE agent = 'tutor' AND userid IS NOT NULL AND courseid IS NOT NULL
), daily AS (
    SELECT userid, courseid, day,
           count(DISTINCT session_id) AS sessions,
           count(*) AS turns,
           count(*) FILTER (WHERE answer_seeking_blocked) AS answer_seeking_blocked,
           count(*) FILTER (WHERE escalated) AS escalations,
           count(*) FILTER (WHERE guard_flags ? 'off_topic') AS off_topic_turns,
           percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95_duration_ms,
           sum(cost_usd_est) AS cost_usd_est
    FROM turns GROUP BY userid, courseid, day
), daily_kcs AS (
    SELECT userid, courseid, day, jsonb_agg(DISTINCT code ORDER BY code) AS kc_codes
    FROM turns CROSS JOIN LATERAL jsonb_array_elements_text(kc_codes) AS codes(code)
    GROUP BY userid, courseid, day
)
SELECT userid, courseid, day, sessions, turns, coalesce(kc_codes, '[]'::jsonb) AS kc_codes,
       answer_seeking_blocked, escalations, off_topic_turns, p95_duration_ms, cost_usd_est
FROM daily LEFT JOIN daily_kcs USING (userid, courseid, day)
"""


def _view_schema() -> str:
    context = op.get_context()
    schema = _SCHEMA
    if not context.as_sql:
        schema = (
            op.get_bind()
            .get_execution_options()
            .get("schema_translate_map", {})
            .get(_SCHEMA, _SCHEMA)
        )
    return context.dialect.identifier_preparer.quote_schema(schema)


def upgrade() -> None:
    op.create_table(
        "agent_trace",
        sa.Column("trace_id", sa.Uuid(), primary_key=True),
        sa.Column("agent", sa.Text(), nullable=False),
        sa.Column("session_id", sa.Text()),
        sa.Column("turn_no", sa.Integer()),
        sa.Column("userid", sa.BigInteger()),
        sa.Column("courseid", sa.BigInteger()),
        sa.Column("cmid", sa.BigInteger()),
        sa.Column("mode", sa.Text()),
        sa.Column("attempt_state", sa.Text()),
        sa.Column("provider", sa.Text()),
        sa.Column("model", sa.Text()),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("ttfb_ms", sa.Integer()),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error_type", sa.Text()),
        sa.Column("llm_rounds", sa.Integer(), nullable=False),
        sa.Column("tool_calls", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.BigInteger(), nullable=False),
        sa.Column("output_tokens", sa.BigInteger(), nullable=False),
        sa.Column("cache_read_tokens", sa.BigInteger(), nullable=False),
        sa.Column("cost_usd_est", sa.Numeric(18, 9), nullable=False),
        sa.Column("guard_flags", JSONB(), nullable=False),
        sa.Column("kc_codes", JSONB(), nullable=False),
        sa.Column("hint_level", sa.Integer()),
        sa.Column("answer_seeking_blocked", sa.Boolean(), nullable=False),
        sa.Column("escalated", sa.Boolean(), nullable=False),
        sa.Column("truncated", sa.Boolean(), nullable=False),
        schema=_SCHEMA,
    )
    for column in ("session_id", "started_at"):
        op.create_index(
            f"ix_aitutor_agent_trace_{column}", "agent_trace", [column], schema=_SCHEMA
        )
    op.create_table(
        "agent_span",
        sa.Column("span_id", sa.Uuid(), primary_key=True),
        sa.Column(
            "trace_id",
            sa.Uuid(),
            sa.ForeignKey("aitutor.agent_trace.trace_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("parent_span_id", sa.Uuid()),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error_type", sa.Text()),
        sa.Column("attrs", JSONB(), nullable=False),
        sa.Column("attrs_dropped", sa.Integer(), nullable=False),
        schema=_SCHEMA,
    )
    op.create_index(
        "ix_aitutor_agent_span_trace_id", "agent_span", ["trace_id"], schema=_SCHEMA
    )
    for table in _LINKED:
        op.add_column(table, sa.Column("trace_id", sa.Uuid()), schema=_SCHEMA)
        op.create_index(
            f"ix_aitutor_{table}_trace_id", table, ["trace_id"], schema=_SCHEMA
        )
    op.execute(_DAILY.replace("aitutor.", f"{_view_schema()}."))


def downgrade() -> None:
    op.execute(f"DROP VIEW {_view_schema()}.v_student_tutor_daily")
    for table in reversed(_LINKED):
        op.drop_index(f"ix_aitutor_{table}_trace_id", table_name=table, schema=_SCHEMA)
        op.drop_column(table, "trace_id", schema=_SCHEMA)
    op.drop_table("agent_span", schema=_SCHEMA)
    op.drop_table("agent_trace", schema=_SCHEMA)
