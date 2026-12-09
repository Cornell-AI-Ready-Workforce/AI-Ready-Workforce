-- Raise stale non-running counters only. Run after an unfavorable census and before either build.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL row_security = on;

DO $$
DECLARE
    tenant text;
    updated bigint;
    repaired bigint := 0;
    still_running bigint := 0;
BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN ('20261202_0001_query_indexes', '20261209_0001_job_status_checks')) <> 1
            FROM public.alembic_version) THEN
        RAISE EXCEPTION 'job-attempt-counter-repair: unexpected database revision';
    END IF;
    FOR tenant IN
        SELECT id FROM public.organizations
        UNION SELECT tenant_id FROM public.tenant_public_profiles
        UNION SELECT tenant_id FROM public.job_dispatch_summary
        UNION SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '')
            WHERE NULLIF(current_setting('aiw.migration_tenant_id', true), '') IS NOT NULL
    LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        UPDATE public.job_runs AS j
        SET attempt_count = a.last_no,
            max_attempts = j.max_attempts + (a.last_no - j.attempt_count)
        FROM (
            SELECT job_id, max(attempt_no) AS last_no
            FROM (
                SELECT job_id, attempt_no FROM public.job_attempts WHERE tenant_id = tenant
                UNION ALL
                SELECT job_id, job_attempt FROM public.score_runs
                WHERE tenant_id = tenant AND job_id IS NOT NULL AND job_attempt IS NOT NULL
            ) AS persisted
            GROUP BY job_id
        ) AS a
        WHERE j.tenant_id = tenant AND j.id = a.job_id AND j.status <> 'running'
            AND j.attempt_count < a.last_no;
        GET DIAGNOSTICS updated = ROW_COUNT;
        repaired := repaired + updated;
        still_running := still_running + (
            SELECT count(*)
            FROM public.job_runs AS j
            WHERE j.tenant_id = tenant AND j.status = 'running' AND (
                EXISTS (
                    SELECT 1 FROM public.job_attempts AS a
                    WHERE a.tenant_id = tenant AND a.job_id = j.id AND a.attempt_no > j.attempt_count
                )
                OR EXISTS (
                    SELECT 1 FROM public.score_runs AS s
                    WHERE s.tenant_id = tenant AND s.job_id = j.id AND s.job_attempt > j.attempt_count
                )
            )
        );
    END LOOP;
    RAISE NOTICE 'job-attempt-counter-repair: repaired %; stale running %', repaired, still_running;
EXCEPTION
    WHEN query_canceled OR OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'job-attempt-counter-repair: failed SQLSTATE ' || SQLSTATE;
END $$;
COMMIT;
