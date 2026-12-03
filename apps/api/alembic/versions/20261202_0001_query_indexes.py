"""Index tenant entry, job, spend, employee link and upload batch reads.

Production builds each index with its one-shot in deploy/aws/one-shots/query-indexes-*.sql, then
query-indexes.sql checks all five and advances alembic_version. This migration runs the same
statements in one transaction for development, test and isolated databases.
"""
from alembic import op

revision = "20261202_0001_query_indexes"
down_revision = "20261113_0001_call_metrics"
branch_labels = None
depends_on = None

# INCLUDE holds the entry filter columns, so PostgreSQL can use an index-only scan.
INDEX_SQL = {
    "ix_event_logs_session_started": (
        "CREATE INDEX CONCURRENTLY ix_event_logs_session_started ON public.event_logs "
        "(tenant_id, session_id, created_at) INCLUDE (producer, actor, trust_class) "
        "WHERE event_type = 'session_started';"
    ),
    "ix_job_runs_tenant_created": (
        "CREATE INDEX CONCURRENTLY ix_job_runs_tenant_created ON public.job_runs (tenant_id, created_at);"
    ),
    "ix_llm_call_records_tenant_created_at": (
        "CREATE INDEX CONCURRENTLY ix_llm_call_records_tenant_created_at ON public.llm_call_records "
        "(tenant_id, created_at);"
    ),
    "ix_employee_links_tenant_batch_row": (
        "CREATE INDEX CONCURRENTLY ix_employee_links_tenant_batch_row ON public.employee_links "
        "(tenant_id, batch_id, row_number);"
    ),
    "ix_employee_upload_batches_tenant_scenario": (
        "CREATE INDEX CONCURRENTLY ix_employee_upload_batches_tenant_scenario ON public.employee_upload_batches "
        "(tenant_id, scenario_id);"
    ),
}


def upgrade():
    # Alembic runs every step in one transaction, which CONCURRENTLY cannot join.
    for statement in INDEX_SQL.values():
        op.execute(statement.replace(" CONCURRENTLY", "", 1))


def downgrade():
    for name in reversed(INDEX_SQL):
        op.drop_index(name)
