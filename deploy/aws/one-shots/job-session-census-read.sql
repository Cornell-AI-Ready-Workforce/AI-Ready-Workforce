-- Read-only counts under forced RLS. See job-session-census-read.md.
BEGIN;
SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL row_security = on;

DO $$
DECLARE
    tenant text;
    item record;
    source text;
    tables text[] := ARRAY['job_runs', 'job_attempts', 'sessions', 'score_runs'];
    sources text[] := '{}';
    statuses text[] := '{}';
    counts bigint[] := '{}';
    total bigint;
    estimate text;
    duplicate_numbers bigint := 0;
    multiple_running bigint := 0;
    final_running bigint := 0;
    stale_counters bigint := 0;
    stale_scores_only bigint := 0;
BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN (
                '20261202_0001_query_indexes',
                '20261209_0001_job_status_checks',
                '20261209_0002_job_attempt_rules',
                '20261209_0003_dispatch_summary',
                '20261217_0001_tryout_keys',
                '20261218_0001_result_per_run',
                '20261225_0001_queue_indexes'
            )) <> 1
            FROM public.alembic_version) THEN
        RAISE EXCEPTION 'job-session-census: unexpected database revision';
    END IF;

    FOR tenant IN
        SELECT id FROM public.organizations
        UNION SELECT tenant_id FROM public.tenant_public_profiles
        UNION SELECT tenant_id FROM public.job_dispatch_summary
        UNION SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '')
            WHERE NULLIF(current_setting('aiw.migration_tenant_id', true), '') IS NOT NULL
    LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        FOR item IN
            SELECT 'job_runs' AS t, status, count(*) AS n FROM public.job_runs
                WHERE tenant_id = tenant GROUP BY status
            UNION ALL SELECT 'job_attempts', status, count(*) FROM public.job_attempts
                WHERE tenant_id = tenant GROUP BY status
            UNION ALL SELECT 'sessions', status, count(*) FROM public.sessions
                WHERE tenant_id = tenant GROUP BY status
            UNION ALL SELECT 'score_runs', status, count(*) FROM public.score_runs
                WHERE tenant_id = tenant GROUP BY status
        LOOP
            sources := sources || item.t;
            statuses := statuses || item.status;
            counts := counts || item.n;
        END LOOP;

        duplicate_numbers := duplicate_numbers + (
            SELECT count(*) FROM (
                SELECT 1 FROM public.job_attempts WHERE tenant_id = tenant
                GROUP BY job_id, attempt_no HAVING count(*) > 1
            ) AS duplicates
        );
        multiple_running := multiple_running + (
            SELECT count(*) FROM (
                SELECT 1 FROM public.job_attempts WHERE tenant_id = tenant AND status = 'running'
                GROUP BY job_id HAVING count(*) > 1
            ) AS duplicates
        );
        final_running := final_running + (
            SELECT count(*) FROM public.job_attempts AS a
            JOIN public.job_runs AS j ON j.tenant_id = a.tenant_id AND j.id = a.job_id
            WHERE a.tenant_id = tenant AND a.status = 'running' AND j.status IN ('completed', 'failed_permanent')
        );
        SELECT count(*) FILTER (WHERE j.stale_attempt) AS by_attempt,
               count(*) FILTER (WHERE NOT j.stale_attempt AND EXISTS (
                   SELECT 1 FROM public.score_runs AS s
                   WHERE s.tenant_id = tenant AND s.job_id = j.id AND s.job_attempt > j.attempt_count
               )) AS by_score_only
        INTO item
        FROM (
            SELECT j.id, j.attempt_count, EXISTS (
                SELECT 1 FROM public.job_attempts AS a
                WHERE a.tenant_id = tenant AND a.job_id = j.id AND a.attempt_no > j.attempt_count
            ) AS stale_attempt
            FROM public.job_runs AS j WHERE j.tenant_id = tenant
        ) AS j;
        stale_counters := stale_counters + item.by_attempt;
        stale_scores_only := stale_scores_only + item.by_score_only;
    END LOOP;

    FOREACH source IN ARRAY tables LOOP
        total := 0;
        FOR item IN
            SELECT CASE
                WHEN t = 'sessions' AND status IN ('active', 'ready', 'in_progress', 'submitted', 'scored', 'void', 'completed') THEN status
                WHEN t = 'job_runs' AND status IN ('pending', 'running', 'retrying', 'completed', 'failed_permanent') THEN status
                WHEN t = 'job_attempts' AND status IN ('running', 'completed', 'failed', 'interrupted') THEN status
                WHEN t = 'score_runs' AND status IN ('running', 'completed', 'failed') THEN status
                ELSE '[unrecognized]'
            END AS label, sum(n)::bigint AS amount
            FROM unnest(sources, statuses, counts) AS entries(t, status, n)
            WHERE t = source GROUP BY t, status ORDER BY label, amount
        LOOP
            total := total + item.amount;
            RAISE NOTICE 'job-session-census: % status % %', source, item.label, item.amount;
        END LOOP;
        RAISE NOTICE 'job-session-census: %_total %', source, total;
        SELECT CASE WHEN reltuples < 0 THEN 'unknown' ELSE round(reltuples)::bigint::text END INTO estimate
        FROM pg_catalog.pg_class WHERE oid = to_regclass('public.' || source);
        RAISE NOTICE 'job-session-census: coverage table=% counted=% estimate=%',
            source, total, COALESCE(estimate, 'unknown');
    END LOOP;
    RAISE NOTICE 'job-session-census: duplicate_attempt_numbers %', duplicate_numbers;
    RAISE NOTICE 'job-session-census: jobs_with_multiple_running_attempts %', multiple_running;
    RAISE NOTICE 'job-session-census: running_attempts_on_final_jobs %', final_running;
    RAISE NOTICE 'job-session-census: jobs_with_stale_attempt_count %', stale_counters;
    RAISE NOTICE 'job-session-census: jobs_with_stale_score_attempt_count_only %', stale_scores_only;
EXCEPTION
    WHEN query_canceled OR OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'job-session-census: failed SQLSTATE ' || SQLSTATE;
END $$;
ROLLBACK;
