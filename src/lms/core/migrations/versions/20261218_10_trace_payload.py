"""Store opt-in Tutor trace payloads with independent retention."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "20261218_10"
down_revision = "20261218_09"
branch_labels = None
depends_on = None

_SCHEMA = "aitutor"
_TABLE = "agent_trace_payload"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "trace_id",
            sa.Uuid(),
            sa.ForeignKey("aitutor.agent_trace.trace_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('reasoning', 'prompt', 'tool_io', 'retrieval', 'guard', 'answer')",
            name="ck_agent_trace_payload_kind",
        ),
        sa.CheckConstraint(
            "octet_length(payload::text) <= 32768", name="ck_agent_trace_payload_size"
        ),
        schema=_SCHEMA,
    )
    op.create_index(
        "ix_agent_trace_payload_trace_id_kind",
        _TABLE,
        ["trace_id", "kind"],
        schema=_SCHEMA,
    )
    op.create_index(
        "ix_agent_trace_payload_created_at", _TABLE, ["created_at"], schema=_SCHEMA
    )


def downgrade() -> None:
    op.drop_table(_TABLE, schema=_SCHEMA)
