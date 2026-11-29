"""Preserve the submitting span across durable job attempts."""
from alembic import op
import sqlalchemy as sa

revision = "20261001_0001_job_trace"
down_revision = "20260930_0004_org_entry"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("job_runs", sa.Column("trace_parent", sa.String(55), nullable=True))


def downgrade():
    op.drop_column("job_runs", "trace_parent")
