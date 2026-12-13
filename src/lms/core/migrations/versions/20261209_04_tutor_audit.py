"""Create the Tutor chat, tool call, and guard event audit tables."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "20261209_04"
down_revision = "20261208_03"
branch_labels = None
depends_on = None

_SCHEMA = "aitutor"


def _create(table: str, *columns: sa.Column) -> None:
    op.create_table(
        table,
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("session_id", sa.Text(), nullable=False),
        *columns,
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        schema=_SCHEMA,
    )
    op.create_index(
        f"ix_{_SCHEMA}_{table}_session_id", table, ["session_id"], schema=_SCHEMA
    )


def upgrade() -> None:
    _create(
        "chat_message",
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("guard_flags", JSONB(), nullable=False),
    )
    _create(
        "tool_call_log",
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("input_json", JSONB(), nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("error_code", sa.Text()),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
    )
    _create(
        "guard_event",
        sa.Column("layer", sa.Text(), nullable=False),
        sa.Column("rule", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("details", JSONB(), nullable=False),
    )


def downgrade() -> None:
    for table in ("guard_event", "tool_call_log", "chat_message"):
        op.drop_table(table, schema=_SCHEMA)
