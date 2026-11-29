"""Organization lifecycle status: active, suspended or archived."""
from alembic import op
import sqlalchemy as sa

revision = "20261006_0001_org_status"
down_revision = "20261004_0002_feedback_assistant"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("organizations", sa.Column("status", sa.Text(), nullable=False, server_default="active"))
    op.create_check_constraint("ck_organizations_status", "organizations", "status IN ('active', 'suspended', 'archived')")


def downgrade():
    op.drop_constraint("ck_organizations_status", "organizations", type_="check")
    op.drop_column("organizations", "status")
