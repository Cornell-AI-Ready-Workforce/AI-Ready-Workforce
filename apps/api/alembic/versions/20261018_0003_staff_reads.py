"""Bound the staff fairness history list (#405)."""
from alembic import op

revision = "20261018_0003_staff_reads"
down_revision = "20261018_0002_hot_reads"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_fairness_smoke_runs_tenant_created", "fairness_smoke_runs", ["tenant_id", "created_at"])


def downgrade():
    op.drop_index("ix_fairness_smoke_runs_tenant_created", table_name="fairness_smoke_runs")
