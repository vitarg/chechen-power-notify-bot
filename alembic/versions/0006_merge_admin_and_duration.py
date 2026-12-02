"""Join the independent admin and outage schedule migrations."""

revision = "0006_merge_admin_and_duration"
down_revision = ("0004_admin_analytics_and_logs", "0005_approximate_duration")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
