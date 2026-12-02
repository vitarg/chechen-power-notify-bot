"""Таблицы снимков метрик и логов для админки.

Revision ID: 0004_admin_analytics_and_logs
Revises: 0003_miniapp_source_snapshot
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0004_admin_analytics_and_logs"
down_revision = "0003_miniapp_source_snapshot"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "metric_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("total_users", sa.Integer(), server_default="0", nullable=False),
        sa.Column("active_users", sa.Integer(), server_default="0", nullable=False),
        sa.Column("subscribed_users", sa.Integer(), server_default="0", nullable=False),
        sa.Column("multi_zone_users", sa.Integer(), server_default="0", nullable=False),
        sa.Column("total_subscriptions", sa.Integer(), server_default="0", nullable=False),
        sa.Column("channel_subscribers", sa.Integer(), nullable=True),
    )
    op.create_index("ix_metric_snapshots_recorded_at", "metric_snapshots", ["recorded_at"])

    op.create_table(
        "admin_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("level", sa.String(length=16), nullable=False),
        sa.Column("category", sa.String(length=64), server_default="system", nullable=False),
        sa.Column("logger_name", sa.String(length=128), server_default="app", nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=True),
    )
    op.create_index("ix_admin_logs_created_at", "admin_logs", ["created_at"])
    op.create_index("ix_admin_logs_level", "admin_logs", ["level"])
    op.create_index("ix_admin_logs_category", "admin_logs", ["category"])


def downgrade() -> None:
    op.drop_index("ix_admin_logs_category", table_name="admin_logs")
    op.drop_index("ix_admin_logs_level", table_name="admin_logs")
    op.drop_index("ix_admin_logs_created_at", table_name="admin_logs")
    op.drop_table("admin_logs")

    op.drop_index("ix_metric_snapshots_recorded_at", table_name="metric_snapshots")
    op.drop_table("metric_snapshots")
