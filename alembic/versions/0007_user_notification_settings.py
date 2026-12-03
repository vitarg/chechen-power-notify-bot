"""Add user notification preferences (reminders toggle and quiet hours)."""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0007_user_notification_settings"
down_revision = "0006_merge_admin_and_duration"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("reminders_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.add_column(
        "users",
        sa.Column("quiet_hours_start", sa.SmallInteger(), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column("quiet_hours_end", sa.SmallInteger(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("users", "quiet_hours_end")
    op.drop_column("users", "quiet_hours_start")
    op.drop_column("users", "reminders_enabled")
