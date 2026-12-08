"""Create LLM usage and batch metadata tables."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "20261208_01"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "llm_batches",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("task", sa.Text(), nullable=False),
        sa.Column("refs", JSONB(), nullable=False),
        schema="aitutor",
    )
    op.create_table(
        "llm_usage",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("task", sa.Text(), nullable=False),
        sa.Column("ref", sa.Text()),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("request_id", sa.Text(), nullable=False),
        sa.Column("batch_id", sa.Text()),
        sa.Column("input_tokens", sa.BigInteger(), nullable=False),
        sa.Column("output_tokens", sa.BigInteger(), nullable=False),
        sa.Column("cache_creation_input_tokens", sa.BigInteger(), nullable=False),
        sa.Column("cache_read_input_tokens", sa.BigInteger(), nullable=False),
        sa.Column("stop_reason", sa.Text()),
        sa.Column("cost_usd_est", sa.Numeric(18, 9), nullable=False),
        sa.UniqueConstraint(
            "batch_id", "request_id", name="uq_llm_usage_batch_request"
        ),
        schema="aitutor",
    )


def downgrade() -> None:
    op.drop_table("llm_usage", schema="aitutor")
    op.drop_table("llm_batches", schema="aitutor")
