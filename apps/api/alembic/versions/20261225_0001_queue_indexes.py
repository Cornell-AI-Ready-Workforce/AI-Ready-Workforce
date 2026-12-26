"""Index queue counters and recent completions.

The shared database uses the concurrent queue-indexes one-shots. Alembic builds
the same indexes transactionally for local and drained isolated databases.
"""
from alembic import op

revision = "20261225_0001_queue_indexes"
down_revision = "20261218_0001_result_per_run"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE INDEX ix_job_runs_queue_failures ON public.job_runs (tenant_id, status)
        WHERE status IN ('running', 'failed_permanent')
    """)
    op.execute("""
        CREATE INDEX ix_job_runs_queue_completed ON public.job_runs
        (tenant_id, completed_at, updated_at)
        INCLUDE (job_type, created_at)
        WHERE status = 'completed'
    """)


def downgrade() -> None:
    op.drop_index("ix_job_runs_queue_completed", table_name="job_runs")
    op.drop_index("ix_job_runs_queue_failures", table_name="job_runs")
