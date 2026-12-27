"""Record when new outbox messages are queued."""

import sqlalchemy as sa
from alembic import op

revision = "20261228_02"
down_revision = "20261228_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "notification_outbox",
        sa.Column("created_at", sa.DateTime(timezone=True)),
        schema="aitutor",
    )


def downgrade() -> None:
    op.drop_column("notification_outbox", "created_at", schema="aitutor")
