"""Record the first valid Telegram start payload."""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0008_user_start_source"
down_revision = "0007_user_notification_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("start_source", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "start_source")
