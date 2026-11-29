"""Per-organization study and tryout entry configuration."""
from alembic import op
import sqlalchemy as sa

revision = "20260930_0004_org_entry"
down_revision = "20260930_0003_scenario_refs"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("organizations", sa.Column("study_entry_run_id", sa.String(36), nullable=True))
    op.add_column("organizations", sa.Column("open_entry_run_id", sa.String(36), nullable=True))
    op.add_column("organizations", sa.Column("study_completion_redirect_url", sa.Text(), nullable=True))
    op.add_column("organizations", sa.Column("study_completion_code", sa.Text(), nullable=True))


def downgrade():
    for column in ("study_completion_code", "study_completion_redirect_url", "open_entry_run_id", "study_entry_run_id"):
        op.drop_column("organizations", column)
