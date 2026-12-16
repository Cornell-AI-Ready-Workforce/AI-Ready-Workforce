-- Read-only counts under forced RLS. See job-attempt-duplicates-read.md.
BEGIN;
SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL row_security = on;

DO $$
DECLARE
    tenant text;
    item record;
    -- Keep totals visible even when the tenant registry is empty.
    labels text[] := ARRAY[
        'duplicate_groups', 'rows_in_groups', 'jobs_affected', 'tenants_affected', 'sessions_affected',
        'exact_copies', 'matching_score_run', 'multiple_matching_score_runs', 'job_has_score_run',
        'attempt_count above', 'attempt_count equal', 'attempt_count below'
    ];
    counts bigint[] := array_fill(0::bigint, ARRAY[cardinality(labels)]);
BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN (
            '20261202_0001_query_indexes', '20261209_0001_job_status_checks')) <> 1
            FROM public.alembic_version) THEN
        RAISE EXCEPTION 'job-attempt-duplicates: unexpected database revision';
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
            -- Count every distinct number before filtering out singletons.
            WITH numbers AS (
                SELECT job_id, attempt_no, count(*) AS n, count(*) OVER (PARTITION BY job_id) AS stored
                FROM public.job_attempts WHERE tenant_id = tenant GROUP BY job_id, attempt_no
            ), duplicates AS (
                SELECT d.*, j.attempt_count, a.*, r.*,
                    CASE WHEN j.job_type IN (
                        'feedback_chat_reply', 'generate', 'score', 'annotate_segments', 'redteam', 'export',
                        'research_export', 'evidence_packet', 'quality_evaluate', 'interpretation_generate',
                        'candidate_debrief_summary', 'fairness_smoke_run', 'memory_reindex', 'session_digest_refresh',
                        'send_email', 'assessment_autorevoke', 'session_timebox_sweep'
                    ) THEN j.job_type ELSE '[unrecognized]' END AS kind,
                    CASE WHEN j.status IN ('pending', 'running', 'retrying', 'completed', 'failed_permanent')
                         THEN j.status ELSE '[unrecognized]' END AS job_status,
                    s.id AS session_id,
                    CASE WHEN s.status IN ('active', 'ready', 'in_progress', 'submitted', 'scored', 'void', 'completed')
                         THEN s.status ELSE '[unrecognized]' END AS session_status
                FROM numbers AS d
                JOIN public.job_runs AS j ON j.tenant_id = tenant AND j.id = d.job_id
                LEFT JOIN public.sessions AS s ON s.tenant_id = tenant AND j.target_type = 'session' AND s.id = j.target_id
                CROSS JOIN LATERAL (
                    SELECT min(started_at) AS first_start, max(started_at) - min(started_at) AS gap,
                        count(DISTINCT (status, error_code, error_detail)) = 1 AS exact_copy,
                        string_agg(safe_status, '+' ORDER BY safe_status COLLATE "C") AS statuses
                    FROM (
                        SELECT started_at, status, error_code, error_detail,
                            CASE WHEN status IN ('running', 'completed', 'failed', 'interrupted')
                                 THEN status ELSE '[unrecognized]' END AS safe_status
                        FROM public.job_attempts
                        WHERE tenant_id = tenant AND job_id = d.job_id AND attempt_no = d.attempt_no
                    ) AS attempts
                ) AS a
                CROSS JOIN LATERAL (
                    SELECT count(*) AS runs, count(*) FILTER (WHERE job_attempt = d.attempt_no) AS matches
                    FROM public.score_runs WHERE tenant_id = tenant AND job_id = d.job_id
                ) AS r
                WHERE d.n > 1
            )
            SELECT 'duplicate_groups' AS label, count(*) AS amount FROM duplicates
            UNION ALL SELECT 'rows_in_groups', COALESCE(sum(n), 0) FROM duplicates
            UNION ALL SELECT 'jobs_affected', count(DISTINCT job_id) FROM duplicates
            UNION ALL SELECT 'tenants_affected', (count(*) > 0)::int FROM duplicates
            UNION ALL SELECT 'sessions_affected', count(DISTINCT session_id) FROM duplicates
            UNION ALL SELECT 'exact_copies', count(*) FROM duplicates WHERE exact_copy
            UNION ALL SELECT 'matching_score_run', count(*) FROM duplicates WHERE matches > 0
            UNION ALL SELECT 'multiple_matching_score_runs', count(*) FROM duplicates WHERE matches > 1
            UNION ALL SELECT 'job_has_score_run', count(*) FROM duplicates WHERE runs > 0
            UNION ALL SELECT 'attempt_count above', count(DISTINCT job_id) FROM duplicates WHERE attempt_count > stored
            UNION ALL SELECT 'attempt_count equal', count(DISTINCT job_id) FROM duplicates WHERE attempt_count = stored
            UNION ALL SELECT 'attempt_count below', count(DISTINCT job_id) FROM duplicates WHERE attempt_count < stored
            UNION ALL SELECT 'session_status ' || session_status, count(DISTINCT session_id)
                FROM duplicates WHERE session_id IS NOT NULL GROUP BY session_status
            UNION ALL SELECT label, count(*) FROM duplicates CROSS JOIN LATERAL (VALUES
                ('job_type ' || kind),
                ('job_status ' || job_status),
                ('group_size ' || CASE n WHEN 2 THEN '2' WHEN 3 THEN '3' ELSE '4+' END),
                ('attempt_no ' || CASE WHEN attempt_no IN (1, 2) THEN attempt_no::text
                                       WHEN attempt_no >= 3 THEN '3+' ELSE '[unrecognized]' END),
                ('attempt_statuses ' || statuses),
                ('first_month ' || to_char(first_start AT TIME ZONE 'UTC', 'YYYY-MM')),
                ('gap ' || CASE WHEN gap < interval '1 second' THEN 'under_1s'
                                WHEN gap < interval '1 minute' THEN '1s_to_under_1m'
                                WHEN gap < interval '1 hour' THEN '1m_to_under_1h' ELSE '1h+' END)
            ) AS breakdown(label) GROUP BY label
        LOOP
            labels := labels || item.label;
            counts := counts || item.amount::bigint;
        END LOOP;
    END LOOP;

    FOR item IN
        SELECT label, sum(n) AS amount FROM unnest(labels, counts) AS entries(label, n)
        GROUP BY label ORDER BY label COLLATE "C"
    LOOP
        RAISE NOTICE 'job-attempt-duplicates: % %', item.label, item.amount;
    END LOOP;
EXCEPTION
    WHEN query_canceled OR OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'job-attempt-duplicates: failed SQLSTATE ' || SQLSTATE;
END $$;
ROLLBACK;
