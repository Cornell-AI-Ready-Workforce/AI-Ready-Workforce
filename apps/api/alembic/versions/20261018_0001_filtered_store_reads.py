"""Index growing-table lookups used by request and worker paths (#398)."""
from alembic import op

revision = "20261018_0001_filtered_reads"
down_revision = "20261012_0001_llm_linkage"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index(
        "ix_job_runs_tenant_target_job", "job_runs",
        ["tenant_id", "target_type", "target_id", "job_type"],
    )
    op.create_index("ix_audit_logs_resource_tenant", "audit_logs", ["resource_id", "tenant_id"])
    op.create_index("ix_human_reviews_tenant_reviewer", "human_reviews", ["tenant_id", "reviewer_id"])


def downgrade():
    op.drop_index("ix_human_reviews_tenant_reviewer", table_name="human_reviews")
    op.drop_index("ix_audit_logs_resource_tenant", table_name="audit_logs")
    op.drop_index("ix_job_runs_tenant_target_job", table_name="job_runs")
