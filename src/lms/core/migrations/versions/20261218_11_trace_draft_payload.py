"""Allow rejected Tutor drafts as trace payloads."""

from alembic import op

revision = "20261218_11"
down_revision = "20261218_10"
branch_labels = None
depends_on = None

_SCHEMA = "aitutor"
_TABLE = "agent_trace_payload"
_CONSTRAINT = "ck_agent_trace_payload_kind"
_ORIGINAL_KINDS = "'reasoning', 'prompt', 'tool_io', 'retrieval', 'guard', 'answer'"


def upgrade() -> None:
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check", schema=_SCHEMA)
    op.create_check_constraint(
        _CONSTRAINT, _TABLE, f"kind IN ({_ORIGINAL_KINDS}, 'draft')", schema=_SCHEMA
    )


def downgrade() -> None:
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check", schema=_SCHEMA)
    op.execute(f"DELETE FROM {_SCHEMA}.{_TABLE} WHERE kind = 'draft'")
    op.create_check_constraint(
        _CONSTRAINT, _TABLE, f"kind IN ({_ORIGINAL_KINDS})", schema=_SCHEMA
    )
