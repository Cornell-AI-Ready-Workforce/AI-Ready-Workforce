"""Allow at most one score result per tenant and run."""

from alembic import op

revision = "20261218_0001_result_per_run"
down_revision = "20261217_0001_tryout_keys"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("uq_score_results_tenant_run", "score_results", ["tenant_id", "score_run_id"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_score_results_tenant_run", table_name="score_results")
