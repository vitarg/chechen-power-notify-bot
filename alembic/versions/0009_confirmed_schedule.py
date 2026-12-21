"""Keep calendar observations separate from confirmed outage revisions."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0009_confirmed_schedule"
down_revision = "0008_user_start_source"
branch_labels = None
depends_on = None

columns = {
    "source_checks": {"started_at": sa.DateTime(timezone=True), "poll_details": JSONB()},
    "outages": {
        "calendar_start": sa.Date(), "confirmed_at": sa.DateTime(timezone=True),
        "missing_since": sa.DateTime(timezone=True), "pause_reason": sa.Text(),
        "alerted_at": sa.DateTime(timezone=True),
    },
    "outage_segments": {"location_data": JSONB()},
}


def upgrade() -> None:
    for table, fields in columns.items():
        for name, kind in fields.items():
            op.add_column(table, sa.Column(name, kind, nullable=True))


def downgrade() -> None:
    for table, fields in columns.items():
        for name in fields:
            op.drop_column(table, name)
