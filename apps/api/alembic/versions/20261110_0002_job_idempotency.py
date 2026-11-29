"""Allow one job per idempotency key (P0-7, item 33).

submit_job reads the key in the scope `<tenant_id>:<job_type>`; the unique index has the same
columns, and rows without a key stay unconstrained. Production runs job-idempotency.sql, which
repeats this SQL. The guard refuses, and changes nothing, while any key has more than one job.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261110_0002_job_idempotency"
down_revision = "20261110_0001_rubric_writes"
branch_labels = None
depends_on = None

# job_runs has forced RLS, so the owner counts tenant by tenant; the tenant_id predicate keeps a
# session that bypasses RLS from counting a key once per tenant. The SHARE lock holds until the
# index exists, so no duplicate can arrive between the count and the build.
DUPLICATE_GUARD_SQL = """
DO $$
DECLARE
    tenant text;
    previous_tenant text := current_setting('app.current_tenant_id', true);
    duplicate_keys bigint := 0;
    duplicate_jobs bigint := 0;
    tenant_keys bigint;
    tenant_jobs bigint;
BEGIN
    LOCK TABLE public.job_runs IN SHARE MODE;
    -- An isolated data plane has no organizations rows; Alembic binds its tenant (migration_tenant_id).
    FOR tenant IN SELECT id FROM public.organizations UNION SELECT bound FROM (
            SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '') AS bound) AS b
            WHERE bound IS NOT NULL ORDER BY 1 LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        SELECT count(*), coalesce(sum(jobs), 0) INTO tenant_keys, tenant_jobs FROM (
            SELECT count(*) AS jobs FROM public.job_runs
             WHERE tenant_id = tenant AND idempotency_scope IS NOT NULL AND idempotency_key IS NOT NULL
             GROUP BY idempotency_scope, idempotency_key HAVING count(*) > 1
        ) AS duplicates;
        duplicate_keys := duplicate_keys + tenant_keys;
        duplicate_jobs := duplicate_jobs + tenant_jobs;
    END LOOP;
    PERFORM set_config('app.current_tenant_id', COALESCE(previous_tenant, ''), true);
    IF duplicate_keys > 0 THEN
        RAISE EXCEPTION 'uq_job_runs_idempotency refused: % idempotency keys each have more than one job (% jobs). Nothing changed.',
            duplicate_keys, duplicate_jobs;
    END IF;
END $$;
"""


def upgrade():
    # tenant_migration binds the tenant of an isolated data plane; the shared plane binds none.
    config = op.get_context().config
    tenant = config.attributes.get("migration_tenant_id") if config is not None else None
    op.execute(sa.text("SELECT set_config('aiw.migration_tenant_id', :tenant, true)").bindparams(tenant=tenant or ""))
    op.execute(DUPLICATE_GUARD_SQL)
    op.create_index("uq_job_runs_idempotency", "job_runs", ["idempotency_scope", "idempotency_key"],
                    unique=True, postgresql_where=sa.text("idempotency_key IS NOT NULL"))


def downgrade():
    op.drop_index("uq_job_runs_idempotency", table_name="job_runs")
