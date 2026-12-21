"""One delivery journal. Leave notifications intact for the cutover."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0010_notification_log"
down_revision = "0009_confirmed_schedule"
branch_labels = None
depends_on = None

timestamp = sa.DateTime(timezone=True)
columns = {
    "users": [
        sa.Column("forbidden_at", timestamp),
        sa.Column("collect_until", timestamp),
        sa.Column("settings_version", sa.Integer, nullable=False, server_default="0"),
    ],
    "user_zone_subscriptions": [
        sa.Column("mode_version", sa.Integer, nullable=False, server_default="0"),
        sa.Column("previous_mode", sa.String(10)),
        sa.Column("known_check_id", sa.Integer),
    ],
    "outage_segments": [sa.Column("decision", JSONB)],
}


def upgrade():
    for table, additions in columns.items():
        for column in additions:
            op.add_column(table, column)
    op.execute("UPDATE users SET forbidden_at = now() WHERE NOT is_active")
    op.create_table(
        "notification_log",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("notification_type", sa.String(20), nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("silent", sa.Boolean, nullable=False),
        sa.Column("parts", JSONB, nullable=False),
        sa.Column("due_at", timestamp, nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("retry_at", timestamp),
        sa.Column("error", sa.Text),
        sa.Column("telegram_message_id", sa.BigInteger),
        sa.Column("accepted_at", timestamp),
        sa.Column("created_at", timestamp, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", timestamp, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_notification_log_history", "notification_log", ["user_id", "accepted_at"])
    op.create_index("ix_notification_log_retry", "notification_log", ["status", "retry_at"])


def downgrade():
    op.drop_table("notification_log")
    for table, additions in columns.items():
        for column in additions:
            op.drop_column(table, column.name)
