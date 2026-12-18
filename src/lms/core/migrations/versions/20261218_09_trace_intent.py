"""Store Tutor input intent and count answer requests during active attempts."""

import sqlalchemy as sa
from alembic import op

revision = "20261218_09"
down_revision = "20261215_08"
branch_labels = None
depends_on = None

_SCHEMA = "aitutor"


def _schema_name() -> str:
    context = op.get_context()
    if context.as_sql:
        return _SCHEMA
    return (
        op.get_bind()
        .get_execution_options()
        .get("schema_translate_map", {})
        .get(_SCHEMA, _SCHEMA)
    )


def _quote_schema(schema: str) -> str:
    return op.get_context().dialect.identifier_preparer.quote_schema(schema)


def _create_daily_view(schema: str, *, include_intent: bool) -> None:
    intent_fields = ", intent, attempt_state" if include_intent else ""
    answer_requests = (
        ",\n           count(*) FILTER (WHERE intent = 'answer_request' "
        "AND attempt_state = 'inprogress') AS answer_requests"
        if include_intent
        else ""
    )
    answer_column = ", answer_requests" if include_intent else ""
    op.execute(f"""
CREATE OR REPLACE VIEW {schema}.v_student_tutor_daily AS
WITH turns AS (
    SELECT userid, courseid, session_id, answer_seeking_blocked, escalated, guard_flags,
           duration_ms, cost_usd_est, kc_codes{intent_fields},
           (started_at AT TIME ZONE 'Asia/Ho_Chi_Minh')::date AS day
    FROM {schema}.agent_trace
    WHERE agent = 'tutor' AND userid IS NOT NULL AND courseid IS NOT NULL
), daily AS (
    SELECT userid, courseid, day,
           count(DISTINCT session_id) AS sessions,
           count(*) AS turns,
           count(*) FILTER (WHERE answer_seeking_blocked) AS answer_seeking_blocked,
           count(*) FILTER (WHERE escalated) AS escalations,
           count(*) FILTER (WHERE guard_flags ? 'off_topic') AS off_topic_turns,
           percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95_duration_ms,
           sum(cost_usd_est) AS cost_usd_est{answer_requests}
    FROM turns GROUP BY userid, courseid, day
), daily_kcs AS (
    SELECT userid, courseid, day, jsonb_agg(DISTINCT code ORDER BY code) AS kc_codes
    FROM turns CROSS JOIN LATERAL jsonb_array_elements_text(kc_codes) AS codes(code)
    GROUP BY userid, courseid, day
)
SELECT userid, courseid, day, sessions, turns, coalesce(kc_codes, '[]'::jsonb) AS kc_codes,
       answer_seeking_blocked, escalations, off_topic_turns, p95_duration_ms, cost_usd_est{answer_column}
FROM daily LEFT JOIN daily_kcs USING (userid, courseid, day)
""")


def upgrade() -> None:
    schema = _schema_name()
    op.add_column(
        "agent_trace", sa.Column("intent", sa.Text(), nullable=True), schema=schema
    )
    _create_daily_view(_quote_schema(schema), include_intent=True)


def downgrade() -> None:
    schema = _schema_name()
    quoted = _quote_schema(schema)
    op.execute(f"DROP VIEW {quoted}.v_student_tutor_daily")
    op.drop_column("agent_trace", "intent", schema=schema)
    _create_daily_view(quoted, include_intent=False)
