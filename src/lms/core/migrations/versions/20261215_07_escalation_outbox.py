"""Add a durable outbox for Tutor escalations."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "20261215_07"
down_revision = "20261214_06"
branch_labels = None
depends_on = None

_SCHEMA = "aitutor"


def upgrade() -> None:
    op.create_table(
        "escalation_outbox",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        schema=_SCHEMA,
    )
    op.create_index(
        "ix_escalation_outbox_next_attempt_at",
        "escalation_outbox",
        ["next_attempt_at"],
        schema=_SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("escalation_outbox", schema=_SCHEMA)
