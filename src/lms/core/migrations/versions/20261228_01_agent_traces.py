"""Store agent-specific trace metadata."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "20261228_01"
down_revision = "20261227_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agent_trace", sa.Column("fields", JSONB()), schema="aitutor")


def downgrade() -> None:
    op.drop_column("agent_trace", "fields", schema="aitutor")
