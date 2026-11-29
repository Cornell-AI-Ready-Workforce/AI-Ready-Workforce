-- Job idempotency (P0-7, item 33): 20261110_0001_rubric_writes -> 20261110_0002_job_idempotency.
-- Apply before rolling the API and worker. The old images keep working; a duplicate submission they race fails instead of adding a job.
-- The guard refuses, and changes nothing, while any idempotency key has more than one job; the task log gives the counts.
-- SQL repeats the Alembic migration for the production one-shot runner; the parity test covers both paths.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261110_0001_rubric_writes']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261110_0001_rubric_writes before this one-shot';
    END IF;
END $$;

-- Begin Guard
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
-- End Guard

CREATE UNIQUE INDEX uq_job_runs_idempotency ON public.job_runs (idempotency_scope, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

UPDATE alembic_version SET version_num='20261110_0002_job_idempotency' WHERE version_num='20261110_0001_rubric_writes';
COMMIT;

-- Reverse (run only after the API and worker are back on the old images):
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- SET LOCAL statement_timeout = '60s';
-- DO $$ BEGIN
--     IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261110_0002_job_idempotency']::varchar[] THEN
--         RAISE EXCEPTION 'alembic_version was not 20261110_0002_job_idempotency before this one-shot';
--     END IF;
-- END $$;
-- DROP INDEX public.uq_job_runs_idempotency;
-- UPDATE alembic_version SET version_num='20261110_0001_rubric_writes' WHERE version_num='20261110_0002_job_idempotency';
-- COMMIT;
