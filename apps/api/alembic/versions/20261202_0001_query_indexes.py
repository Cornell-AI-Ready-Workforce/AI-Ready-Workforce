"""Bound the operator entry count, the dashboard entry times and the staff job list.

Production builds each index with its one-shot in deploy/aws/one-shots/query-indexes-*.sql, then
query-indexes.sql checks both and advances alembic_version. This migration runs the same
statements in one transaction for development, test and isolated databases.
"""
from alembic import op

revision = "20261202_0001_query_indexes"
down_revision = "20261113_0001_call_metrics"
branch_labels = None
depends_on = None

# INCLUDE holds the entry filter columns, so the entry reads never visit the heap.
INDEX_SQL = {
    "ix_event_logs_session_started": (
        "CREATE INDEX CONCURRENTLY ix_event_logs_session_started ON public.event_logs "
        "(tenant_id, session_id, created_at) INCLUDE (producer, actor, trust_class) "
        "WHERE event_type = 'session_started';"
    ),
    "ix_job_runs_tenant_created": (
        "CREATE INDEX CONCURRENTLY ix_job_runs_tenant_created ON public.job_runs (tenant_id, created_at);"
    ),
}
TABLES = {"ix_event_logs_session_started": "event_logs", "ix_job_runs_tenant_created": "job_runs"}


def upgrade():
    # Alembic runs every step in one transaction, which CONCURRENTLY cannot join.
    for statement in INDEX_SQL.values():
        op.execute(statement.replace(" CONCURRENTLY", "", 1))


def downgrade():
    for name, table in TABLES.items():
        op.drop_index(name, table_name=table)
