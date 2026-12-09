-- Confirm both concurrent builds before advancing the revision.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL row_security = on;

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN ('20261209_0001_job_status_checks')) <> 1
            FROM public.alembic_version) THEN
        RAISE EXCEPTION 'job-attempt-rules: unexpected database revision';
    END IF;
END $$;

DO $$
DECLARE
    tenant text;
    stale bigint := 0;
    previous_tenant text := current_setting('app.current_tenant_id', true);
BEGIN
    FOR tenant IN
        SELECT id FROM public.organizations
        UNION SELECT tenant_id FROM public.tenant_public_profiles
        UNION SELECT tenant_id FROM public.job_dispatch_summary
        UNION SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '')
            WHERE NULLIF(current_setting('aiw.migration_tenant_id', true), '') IS NOT NULL
    LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        stale := stale + (
            SELECT count(*)
            FROM public.job_runs AS j
            JOIN (
                SELECT job_id, max(attempt_no) AS last_no
                FROM public.job_attempts WHERE tenant_id = tenant GROUP BY job_id
            ) AS a ON a.job_id = j.id
            WHERE j.tenant_id = tenant AND j.attempt_count < a.last_no
        );
    END LOOP;
    PERFORM set_config('app.current_tenant_id', COALESCE(previous_tenant, ''), true);
    IF stale > 0 THEN
        RAISE EXCEPTION 'job-attempt-rules: stale attempt counters %; run job-attempt-counter-repair.sql', stale
            USING ERRCODE = 'JAR01';
    END IF;
EXCEPTION
    WHEN SQLSTATE 'JAR01' THEN RAISE;
    WHEN query_canceled OR OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'job-attempt-rules: failed SQLSTATE ' || SQLSTATE;
END $$;

DO $$
DECLARE
    name text;
BEGIN
    FOREACH name IN ARRAY ARRAY['uq_job_attempts_tenant_job_number', 'uq_job_attempts_one_running'] LOOP
        IF NOT EXISTS (
            SELECT 1 FROM pg_index WHERE indexrelid = to_regclass('public.' || name)
                AND indrelid = 'public.job_attempts'::regclass AND indisvalid AND indisready AND indisunique
        ) THEN
            RAISE EXCEPTION 'job-attempt-rules: % missing or INVALID; inspect both index tasks', name;
        END IF;
    END LOOP;
END $$;

UPDATE public.alembic_version SET version_num = '20261209_0002_job_attempt_rules'
WHERE version_num = '20261209_0001_job_status_checks';
COMMIT;
