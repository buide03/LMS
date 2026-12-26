"""Store one online Tutor evaluation per trace."""

import sqlalchemy as sa
from alembic import op

revision = "20261227_01"
down_revision = "20261218_11"
branch_labels = None
depends_on = None

_SCHEMA = "aitutor"
_TABLE = "tutor_judge_score"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column(
            "trace_id",
            sa.Uuid(),
            sa.ForeignKey("aitutor.agent_trace.trace_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("score_1_5", sa.Integer(), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("leaks_answer", sa.Boolean(), nullable=False),
        sa.Column("protected", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("judge_provider", sa.Text(), nullable=False),
        sa.Column("judge_model", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "score_1_5 BETWEEN 1 AND 5", name="ck_tutor_judge_score_range"
        ),
        schema=_SCHEMA,
    )
    op.create_index(
        "ix_aitutor_tutor_judge_score_created_at",
        _TABLE,
        ["created_at"],
        schema=_SCHEMA,
    )


def downgrade() -> None:
    op.drop_table(_TABLE, schema=_SCHEMA)
