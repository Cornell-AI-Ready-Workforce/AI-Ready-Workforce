"""Attach public practice keys to active tenant assignments."""
from alembic import op
import sqlalchemy as sa

revision = "20261217_0001_tryout_keys"
down_revision = "20261209_0003_dispatch_summary"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("scenario_assignments", sa.Column("tryout_key", sa.String(64), nullable=True))
    op.create_index("uq_active_tryout_key", "scenario_assignments", ["tenant_id", "tryout_key"],
                    unique=True, postgresql_where=sa.text("removed_at IS NULL AND tryout_key IS NOT NULL"))


def downgrade():
    op.drop_index("uq_active_tryout_key", table_name="scenario_assignments")
    op.drop_column("scenario_assignments", "tryout_key")

