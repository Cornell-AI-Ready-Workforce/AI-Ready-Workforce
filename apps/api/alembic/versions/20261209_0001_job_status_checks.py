"""Validate the stored job, attempt, and session statuses."""

from alembic import op

revision = "20261209_0001_job_status_checks"
down_revision = "20261202_0001_query_indexes"
branch_labels = None
depends_on = None

STATUS_CHECKS = (
    ("sessions", "ck_sessions_status",
     "status IN ('active', 'ready', 'in_progress', 'submitted', 'scored', 'void', 'completed')"),
    ("job_runs", "ck_job_runs_status", "status IN ('pending', 'running', 'retrying', 'completed', 'failed_permanent')"),
    ("job_attempts", "ck_job_attempts_status", "status IN ('running', 'completed', 'failed', 'interrupted')"),
)


def upgrade():
    # The production one-shots commit the metadata before they start the validation scan.
    for table, name, condition in STATUS_CHECKS:
        op.create_check_constraint(name, table, condition, postgresql_not_valid=True)
    for table, name, _ in STATUS_CHECKS:
        op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}")


def downgrade():
    for table, name, _ in reversed(STATUS_CHECKS):
        op.drop_constraint(name, table, type_="check")
