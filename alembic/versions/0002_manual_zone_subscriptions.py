"""Добавить ручные подписки на зоны.

Revision ID: 0002_manual_zone_subscriptions
Revises: 0001_initial
Create Date: 2026-07-29
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0002_manual_zone_subscriptions"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_zone_subscriptions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("display_name", sa.String(length=255), nullable=False),
        sa.Column("normalized_name", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "normalized_name", name="uq_user_zone_subscriptions_term"),
    )
    op.create_index("ix_user_zone_subscriptions_user_id", "user_zone_subscriptions", ["user_id"], unique=False)
    op.create_index(
        "ix_user_zone_subscriptions_normalized_name",
        "user_zone_subscriptions",
        ["normalized_name"],
        unique=False,
    )
    op.add_column(
        "notifications",
        sa.Column(
            "zone_names",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("notifications", "zone_names")
    op.drop_index("ix_user_zone_subscriptions_normalized_name", table_name="user_zone_subscriptions")
    op.drop_index("ix_user_zone_subscriptions_user_id", table_name="user_zone_subscriptions")
    op.drop_table("user_zone_subscriptions")
