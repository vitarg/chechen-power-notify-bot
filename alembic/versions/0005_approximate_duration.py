"""Preserve an approximate duration when the source gives no end time."""

import sqlalchemy as sa

from alembic import op

revision = "0005_approximate_duration"
down_revision = "0003_miniapp_source_snapshot"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("outage_segments", sa.Column("duration_text", sa.Text(), nullable=True))
    op.alter_column("outage_segments", "ends_at", nullable=True)
    op.create_check_constraint(
        "ck_segment_end_or_duration", "outage_segments", "(ends_at IS NULL) <> (duration_text IS NULL)"
    )


def downgrade() -> None:
    # The previous schema can only represent publications with a known end time.
    op.alter_column("outage_segments", "ends_at", nullable=False)
    op.drop_constraint("ck_segment_end_or_duration", "outage_segments", type_="check")
    op.drop_column("outage_segments", "duration_text")
