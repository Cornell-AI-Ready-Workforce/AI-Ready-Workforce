-- Cancel only the two job attempt builds on this database.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$
DECLARE
    canceled integer;
BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN ('20261209_0001_job_status_checks')) <> 1
            FROM public.alembic_version) THEN
        RAISE EXCEPTION 'job-attempt-index-cancel: unexpected database revision';
    END IF;
    SELECT count(*) FILTER (WHERE pg_cancel_backend(pid)) INTO canceled
    FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()
          AND backend_type = 'client backend' AND state = 'active'
          AND query ~* '(?n)^[[:blank:]]*CREATE UNIQUE INDEX CONCURRENTLY (uq_job_attempts_tenant_job_number|uq_job_attempts_one_running)[[:space:]]+ON[[:space:]]+public[.]';
    RAISE NOTICE 'job-attempt-index-cancel: canceled %', canceled;
END $$;
COMMIT;
