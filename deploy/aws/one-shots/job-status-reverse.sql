-- Abort a partial install or reverse validated checks.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '5s';

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN ('20261202_0001_query_indexes', '20261209_0001_job_status_checks')) <> 1
            FROM public.alembic_version) THEN
        RAISE EXCEPTION 'job-status-reverse: unexpected database revision';
    END IF;
END $$;

ALTER TABLE public.job_attempts DROP CONSTRAINT IF EXISTS ck_job_attempts_status;
COMMIT;

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '5s';

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN ('20261202_0001_query_indexes', '20261209_0001_job_status_checks')) <> 1
            FROM public.alembic_version) THEN
        RAISE EXCEPTION 'job-status-reverse: unexpected database revision';
    END IF;
END $$;

ALTER TABLE public.job_runs DROP CONSTRAINT IF EXISTS ck_job_runs_status;
COMMIT;

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '5s';

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN ('20261202_0001_query_indexes', '20261209_0001_job_status_checks')) <> 1
            FROM public.alembic_version) THEN
        RAISE EXCEPTION 'job-status-reverse: unexpected database revision';
    END IF;
END $$;

ALTER TABLE public.sessions DROP CONSTRAINT IF EXISTS ck_sessions_status;
COMMIT;

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN ('20261202_0001_query_indexes', '20261209_0001_job_status_checks')) <> 1
            FROM public.alembic_version) THEN
        RAISE EXCEPTION 'job-status-reverse: unexpected database revision';
    END IF;
END $$;
UPDATE public.alembic_version SET version_num = '20261202_0001_query_indexes'
WHERE version_num = '20261209_0001_job_status_checks';
COMMIT;
