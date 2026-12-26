\set ON_ERROR_STOP on
-- The release runner sends each DROP returned by the query as a separate autocommit command.
SET lock_timeout = '5s';
SET statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version)
            IS DISTINCT FROM ARRAY['20261218_0001_result_per_run']::varchar[] THEN
        RAISE EXCEPTION 'queue-indexes: recovery requires 20261218_0001_result_per_run';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_stat_activity
        WHERE datname = current_database() AND pid <> pg_backend_pid()
          AND backend_type = 'client backend' AND state = 'active'
          AND query ~* '(?n)^[[:blank:]]*CREATE INDEX CONCURRENTLY (ix_job_runs_queue_failures|ix_job_runs_queue_completed)[[:space:]]+ON[[:space:]]+public[.]') THEN
        RAISE EXCEPTION 'queue-indexes: a build is active; run queue-indexes-cancel.sql and wait for it to stop';
    END IF;
END $$
\g

SELECT format('DROP INDEX CONCURRENTLY IF EXISTS public.%I;', c.relname)
FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
WHERE i.indexrelid IN (
    to_regclass('public.ix_job_runs_queue_failures'),
    to_regclass('public.ix_job_runs_queue_completed')
)
AND NOT i.indisvalid
ORDER BY c.relname
\gexec
