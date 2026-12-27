"""Store the current student rating for a Tutor trace."""

import sqlalchemy as sa
from alembic import op

revision = "20261227_02"
down_revision = "20261227_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tutor_feedback",
        sa.Column(
            "trace_id",
            sa.Uuid(),
            sa.ForeignKey("aitutor.agent_trace.trace_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("userid", sa.BigInteger(), primary_key=True),
        sa.Column("rating", sa.Text(), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("rating IN ('up', 'down')", name="ck_tutor_feedback_rating"),
        schema="aitutor",
    )


def downgrade() -> None:
    op.drop_table("tutor_feedback", schema="aitutor")
