\set ON_ERROR_STOP on
-- The release runner sends each DROP returned by the query as a separate autocommit command.
SET lock_timeout = '5s';
SET statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version)
            IS DISTINCT FROM ARRAY['20261202_0001_query_indexes']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261202_0001_query_indexes before this one-shot';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_stat_activity
        WHERE datname = current_database() AND pid <> pg_backend_pid()
          AND backend_type = 'client backend' AND state = 'active'
          AND query ~* '(?n)^[[:blank:]]*CREATE INDEX CONCURRENTLY (ix_event_logs_session_started|ix_job_runs_tenant_created|ix_llm_call_records_tenant_created_at|ix_employee_links_tenant_batch_row|ix_employee_upload_batches_tenant_scenario)[[:space:]]+ON[[:space:]]+public[.]') THEN
        RAISE EXCEPTION 'query-indexes: a build is active; run query-indexes-cancel.sql and wait for it to stop';
    END IF;
END $$
\g

SELECT format('DROP INDEX CONCURRENTLY IF EXISTS public.%I;', c.relname)
FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
WHERE i.indexrelid IN (
    to_regclass('public.ix_event_logs_session_started'),
    to_regclass('public.ix_job_runs_tenant_created'),
    to_regclass('public.ix_llm_call_records_tenant_created_at'),
    to_regclass('public.ix_employee_links_tenant_batch_row'),
    to_regclass('public.ix_employee_upload_batches_tenant_scenario')
)
ORDER BY c.relname
\gexec

DO $$ BEGIN
    UPDATE alembic_version SET version_num = '20261113_0001_call_metrics'
        WHERE version_num = '20261202_0001_query_indexes';
    IF NOT FOUND THEN
        RAISE EXCEPTION 'query-indexes: revision changed during reverse';
    END IF;
END $$;
