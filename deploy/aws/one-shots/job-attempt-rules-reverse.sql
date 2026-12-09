\set ON_ERROR_STOP on
SET lock_timeout = '5s';
SET statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN ('20261209_0001_job_status_checks', '20261209_0002_job_attempt_rules')) <> 1
            FROM public.alembic_version) THEN
        RAISE EXCEPTION 'job-attempt-rules-reverse: unexpected database revision';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()
          AND backend_type = 'client backend' AND state = 'active'
          AND query ~* '(?n)^[[:blank:]]*CREATE UNIQUE INDEX CONCURRENTLY (uq_job_attempts_tenant_job_number|uq_job_attempts_one_running)[[:space:]]+ON[[:space:]]+public[.]') THEN
        RAISE EXCEPTION 'job-attempt-rules-reverse: cancel active attempt index builds first';
    END IF;
END $$
\g

SELECT format('DROP INDEX CONCURRENTLY IF EXISTS public.%I;', c.relname)
FROM pg_index AS i JOIN pg_class AS c ON c.oid = i.indexrelid
WHERE i.indrelid = 'public.job_attempts'::regclass
    AND i.indexrelid IN (to_regclass('public.uq_job_attempts_tenant_job_number'),
                        to_regclass('public.uq_job_attempts_one_running'))
ORDER BY c.relname
\gexec

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN ('20261209_0001_job_status_checks', '20261209_0002_job_attempt_rules')) <> 1
            FROM public.alembic_version) THEN
        RAISE EXCEPTION 'job-attempt-rules-reverse: unexpected database revision';
    END IF;
END $$;
UPDATE public.alembic_version SET version_num = '20261209_0001_job_status_checks'
WHERE version_num = '20261209_0002_job_attempt_rules';
COMMIT;
