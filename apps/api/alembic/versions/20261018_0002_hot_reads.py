"""Bound audit tail and participant group plans (#408)."""
from alembic import op

revision = "20261018_0002_hot_reads"
down_revision = "20261018_0001_filtered_reads"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_audit_logs_tenant_tail", "audit_logs", ["tenant_id", "created_at", "id"])
    op.create_index("ix_assessment_participants_tenant_group", "assessment_participants",
                    ["tenant_id", "attempt_group_id"])


def downgrade():
    op.drop_index("ix_assessment_participants_tenant_group", table_name="assessment_participants")
    op.drop_index("ix_audit_logs_tenant_tail", table_name="audit_logs")
