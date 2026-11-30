"""Сохранить проверенное расписание для карты.

Revision ID: 0003_miniapp_source_snapshot
Revises: 0002_manual_zone_subscriptions
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0003_miniapp_source_snapshot"
down_revision = "0002_manual_zone_subscriptions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("source_checks", sa.Column("map_snapshot", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("source_checks", "map_snapshot")
