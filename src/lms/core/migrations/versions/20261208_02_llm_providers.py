"""Track the provider and reasoning-token count for LLM calls."""

import sqlalchemy as sa
from alembic import op

revision = "20261208_02"
down_revision = "20261208_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("llm_usage", "llm_batches"):
        op.add_column(
            table,
            sa.Column(
                "provider", sa.Text(), nullable=False, server_default="anthropic"
            ),
            schema="aitutor",
        )
    op.add_column(
        "llm_usage",
        sa.Column(
            "reasoning_tokens", sa.BigInteger(), nullable=False, server_default="0"
        ),
        schema="aitutor",
    )


def downgrade() -> None:
    op.drop_column("llm_usage", "reasoning_tokens", schema="aitutor")
    for table in ("llm_usage", "llm_batches"):
        op.drop_column(table, "provider", schema="aitutor")
