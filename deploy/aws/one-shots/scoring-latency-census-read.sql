-- Scoring latency census: read only, ends in ROLLBACK. Covers scorer calls, score jobs and feedback replies.
-- NOTICE lines hold counts, percentiles, printable tenant ids and fixed code names only. No session, score-run,
-- job, reply or candidate id, prompt, response, argument, heading or event text is printed.
-- Tenant tables are read tenant by tenant under forced RLS; only the shared registries and an isolated-plane
-- binding name tenants. A tenant id outside the printable pattern becomes unprintable; unknown names become other.
-- Cost: calls, jobs, attempts and events have tenant_id indexes, but no shared (tenant_id, created_at) index.
-- Each tenant's history may be scanned before the window filter. Attempt counts and feedback call counts are
-- grouped once and joined; no outer row rescans a materialized CTE. Earliest first claims group all attempt-1 history.
-- JSON reads: scorer request_params.reasoning_tokens and http_status; feedback payload.queue_wait_ms, model_ms
-- and message_id. Only steps purposes parse request_params; these records hold no prompt_messages. This read
-- never selects raw_response_body or tool results. Feedback message ids join counts internally and never print.
-- Invalid JSON and missing numeric fields are counted. Any other JSON data error stops the read with a fixed
-- message and no row text; missing schema also has a fixed message. Calls without a model named in their reply
-- were not stored by _record_calls; those judge/card attempts can be seen only in steps_judge_call logs.
-- Each census file repeats its transaction, guard and tenant loop so operators can run either read independently.
-- All sections use [window_start, window_end), in UTC. Groups under five valid values print the count only.
-- Run: deploy/aws/release_fast_lane.sh schema-one-shot-scoring-latency-census-read <sha>
-- Accepts 20261111_0001_judge_checkpoints, 20261115_0001_score_promotions,
-- 20261113_0001_call_metrics, or 20261202_0001_query_indexes and the job constraint and dispatch revisions.
BEGIN;
SET TRANSACTION READ ONLY;
-- ACCESS SHARE only; give up instead of waiting behind a schema lock.
SET LOCAL statement_timeout = '300s';
SET LOCAL lock_timeout = '5s';
SET LOCAL TIME ZONE 'UTC';

DO $$ BEGIN
    IF (SELECT count(*) <> 1
            OR count(*) FILTER (WHERE version_num IN (
                '20261111_0001_judge_checkpoints',
                '20261115_0001_score_promotions', '20261113_0001_call_metrics',
                '20261202_0001_query_indexes',
                '20261209_0001_job_status_checks',
                '20261209_0002_job_attempt_rules',
                '20261209_0003_dispatch_summary',
                '20261217_0001_tryout_keys',
                '20261218_0001_result_per_run',
                '20261225_0001_queue_indexes'
            )) <> 1
            FROM alembic_version) THEN
        RAISE EXCEPTION USING ERRCODE = 'SLR01',
            MESSAGE = 'alembic_version was not one of '
                || '20261111_0001_judge_checkpoints, 20261115_0001_score_promotions, '
                || '20261113_0001_call_metrics, '
                || '20261202_0001_query_indexes, '
                || '20261209_0001_job_status_checks, '
                || '20261209_0002_job_attempt_rules, '
                || '20261209_0003_dispatch_summary, '
                || '20261217_0001_tryout_keys, '
                || '20261218_0001_result_per_run, '
                || '20261225_0001_queue_indexes before this one-shot';
    END IF;
EXCEPTION
    WHEN SQLSTATE 'SLR01' THEN
        RAISE;
    WHEN undefined_table OR undefined_column THEN
        RAISE EXCEPTION 'scoring-latency-census-read: required schema missing';
    WHEN query_canceled THEN
        RAISE EXCEPTION USING ERRCODE = '57014', MESSAGE = 'scoring-latency-census-read: failed SQLSTATE 57014';
    WHEN OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'scoring-latency-census-read: failed SQLSTATE ' || SQLSTATE;
END $$;

DO $$
DECLARE
    tenant text;
    tenant_label text;
    tenants integer := 0;
    window_end timestamptz := transaction_timestamp();
    window_start timestamptz := transaction_timestamp() - interval '30 days';
    item record;
    required record;
BEGIN
    -- Check every referenced column before printing anything, even on an empty database.
    FOR required IN
        SELECT t, c FROM (VALUES
            ('organizations', 'id'),
            ('tenant_public_profiles', 'tenant_id'),
            ('job_dispatch_summary', 'tenant_id'),
            ('llm_call_records', 'tenant_id session_id purpose dimension score_run_id job_id '
                || 'request_params latency_ms prompt_tokens completion_tokens created_at'),
            ('job_runs', 'id tenant_id job_type status created_at next_attempt_at'),
            ('job_attempts', 'tenant_id job_id attempt_no status started_at completed_at'),
            ('event_logs', 'tenant_id session_id event_type payload created_at')
        ) AS tables(t, columns)
        CROSS JOIN LATERAL unnest(string_to_array(columns, ' ')) AS c
    LOOP
        IF NOT EXISTS (
            SELECT 1 FROM pg_catalog.pg_attribute
            WHERE attrelid = to_regclass('public.' || required.t)
                AND attname = required.c AND attnum > 0 AND NOT attisdropped
        ) THEN
            RAISE EXCEPTION USING ERRCODE = 'SLR02', MESSAGE = 'scoring-latency-census-read: required schema missing';
        END IF;
    END LOOP;
    RAISE NOTICE 'scoring-latency-census-read: window_start=% window_end=%', window_start, window_end;
    -- Same GLOBAL_SHARED registries and isolated-plane binding as lifecycle-census-read.sql.
    FOR tenant IN
        SELECT id FROM public.organizations
        UNION SELECT tenant_id FROM public.tenant_public_profiles
        UNION SELECT tenant_id FROM public.job_dispatch_summary
        UNION SELECT bound FROM (
            SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '') AS bound
        ) AS b WHERE bound IS NOT NULL
        ORDER BY 1
    LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        tenants := tenants + 1;
        tenant_label := CASE
            WHEN tenant COLLATE "C" ~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$' THEN tenant
            ELSE 'unprintable'
        END;
        FOR item IN
            WITH calls AS MATERIALIZED (
                SELECT session_id, purpose, score_run_id, job_id, latency_ms, prompt_tokens, completion_tokens,
                    CASE
                        WHEN dimension IN ('delegation', 'description', 'discernment', 'diligence') THEN dimension
                        WHEN purpose = 'steps_cards' AND dimension = 'review' THEN 'review'
                        WHEN dimension IS NULL THEN 'none'
                        ELSE 'other'
                    END AS dim,
                    CASE
                        WHEN purpose IN ('steps_judge', 'steps_cards')
                            AND pg_input_is_valid(request_params::text, 'jsonb')
                        THEN request_params::text::jsonb
                    END AS params
                FROM public.llm_call_records
                WHERE tenant_id = tenant AND created_at >= window_start AND created_at < window_end
            ), scorer_runs AS (
                SELECT CASE WHEN dim = 'review' THEN 'steps_cards_review' ELSE purpose END AS run_group,
                    score_run_id, count(*)::numeric AS n
                FROM calls
                WHERE purpose IN ('steps_judge', 'steps_cards') AND score_run_id IS NOT NULL
                GROUP BY run_group, score_run_id
            ), feedback_call_counts AS (
                SELECT to_jsonb(job_id) AS message_id, session_id, count(*)::numeric AS n
                FROM calls WHERE job_id IS NOT NULL AND session_id IS NOT NULL
                GROUP BY job_id, session_id
            ), score_jobs AS MATERIALIZED (
                SELECT id, status, created_at, next_attempt_at FROM public.job_runs
                WHERE tenant_id = tenant AND job_type = 'score'
            ), jobs AS MATERIALIZED (
                SELECT id, status, created_at, next_attempt_at FROM score_jobs
                WHERE created_at >= window_start AND created_at < window_end
            ), attempts AS MATERIALIZED (
                SELECT a.job_id, a.attempt_no, a.status, a.started_at, a.completed_at
                FROM public.job_attempts AS a
                JOIN score_jobs AS j ON j.id = a.job_id
                WHERE a.tenant_id = tenant AND a.started_at >= window_start AND a.started_at < window_end
            ), attempt_counts AS (
                SELECT job_id, count(*)::numeric AS n FROM attempts GROUP BY job_id
            ), first_claims AS (
                -- Older requeues could reset the counter. Find the earliest attempt 1 before applying the window.
                SELECT a.job_id, min(a.started_at) AS started_at
                FROM public.job_attempts AS a
                JOIN score_jobs AS j ON j.id = a.job_id
                WHERE a.tenant_id = tenant AND a.attempt_no = 1
                GROUP BY a.job_id
            ), reply_payloads AS (
                SELECT session_id,
                    CASE event_type WHEN 'feedback_chat_reply_delivered' THEN 'delivered' ELSE 'failed' END AS status,
                    CASE WHEN pg_input_is_valid(payload::text, 'jsonb') THEN payload::text::jsonb END AS payload
                FROM public.event_logs
                WHERE tenant_id = tenant
                    AND event_type IN ('feedback_chat_reply_delivered', 'feedback_chat_reply_failed')
                    AND created_at >= window_start AND created_at < window_end
            ), replies AS MATERIALIZED (
                SELECT session_id, status, payload,
                    CASE
                        -- Validate the quoted JSON form without decoding the stored string.
                        WHEN (payload -> 'message_id')::text
                            ~ '^"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"$'
                        THEN payload -> 'message_id'
                    END AS message_id
                FROM reply_payloads
            ), measurements AS (
                SELECT 'scorer_call' AS section, purpose || '_' || dim AS grouping, v.metric, v.value
                FROM calls
                CROSS JOIN LATERAL (VALUES
                    ('latency_ms', CASE WHEN latency_ms >= 0 THEN latency_ms::numeric END),
                    ('prompt_tokens', CASE WHEN prompt_tokens >= 0 THEN prompt_tokens::numeric END),
                    ('completion_tokens', CASE WHEN completion_tokens >= 0 THEN completion_tokens::numeric END),
                    ('reasoning_tokens', CASE
                        WHEN jsonb_typeof(params -> 'reasoning_tokens') = 'number' THEN CASE
                            WHEN (params -> 'reasoning_tokens')::text ~ '^[0-9]{1,18}$'
                            THEN (params -> 'reasoning_tokens')::text::numeric
                        END
                    END)
                ) AS v(metric, value)
                WHERE purpose IN ('steps_judge', 'steps_cards')
                UNION ALL
                SELECT 'scorer_run', run_group, 'calls', n FROM scorer_runs
                UNION ALL
                SELECT 'score_job', 'all', 'attempts', coalesce(a.n, 0)
                FROM jobs AS j LEFT JOIN attempt_counts AS a ON a.job_id = j.id
                UNION ALL
                SELECT 'score_attempt', 'all', 'duration_ms', CASE
                    WHEN completed_at >= started_at THEN extract(epoch FROM completed_at - started_at) * 1000
                END FROM attempts
                UNION ALL
                SELECT 'score_attempt', 'all', 'queue_wait_first_claim_ms',
                    greatest(0, extract(epoch FROM a.started_at - j.created_at) * 1000)
                FROM first_claims AS a JOIN score_jobs AS j ON j.id = a.job_id
                WHERE a.started_at >= window_start AND a.started_at < window_end
                UNION ALL
                SELECT 'score_job', 'all', 'pending_age_ms',
                    greatest(0, extract(epoch FROM window_end - coalesce(next_attempt_at, created_at)) * 1000)
                FROM jobs WHERE status IN ('pending', 'retrying')
                UNION ALL
                SELECT 'feedback_reply', r.status, v.metric, CASE
                    WHEN jsonb_typeof(v.raw) = 'number' THEN CASE
                        WHEN v.raw::text ~ '^[0-9]{1,18}$' THEN v.raw::text::numeric
                    END
                END
                FROM replies AS r
                CROSS JOIN LATERAL (VALUES
                    ('queue_wait_ms', payload -> 'queue_wait_ms'), ('model_ms', payload -> 'model_ms')
                ) AS v(metric, raw)
                UNION ALL
                SELECT 'feedback_reply', r.status, 'model_calls', CASE
                    WHEN r.message_id IS NOT NULL THEN coalesce(c.n, 0)
                END
                FROM replies AS r
                LEFT JOIN feedback_call_counts AS c ON c.message_id = r.message_id AND c.session_id = r.session_id
            ), summaries AS (
                SELECT section, grouping, metric, count(value) AS n, count(*) - count(value) AS missing,
                    percentile_cont(0.50) WITHIN GROUP (ORDER BY value) AS p50,
                    percentile_cont(0.90) WITHIN GROUP (ORDER BY value) AS p90,
                    percentile_cont(0.95) WITHIN GROUP (ORDER BY value) AS p95,
                    max(value) AS maximum
                FROM measurements GROUP BY section, grouping, metric
            ), counts AS (
                SELECT 'scorer_call' AS section, purpose || '_' || dim AS grouping, v.metric,
                    count(*) FILTER (WHERE v.include) AS n
                FROM calls
                CROSS JOIN LATERAL (VALUES
                    ('calls', true), ('params_invalid', params IS NULL), ('score_run_missing', score_run_id IS NULL)
                ) AS v(metric, include)
                WHERE purpose IN ('steps_judge', 'steps_cards')
                GROUP BY purpose, dim, v.metric
                UNION ALL
                SELECT 'scorer_run', run_group,
                    CASE WHEN run_group = 'steps_cards_review' THEN 'over_one_call' ELSE 'over_four_calls' END,
                    count(*) FILTER (WHERE n > CASE WHEN run_group = 'steps_cards_review' THEN 1 ELSE 4 END)
                FROM scorer_runs GROUP BY run_group
                UNION ALL
                SELECT 'scorer_http', purpose || '_' || coalesce(CASE
                    WHEN jsonb_typeof(params -> 'http_status') = 'number' THEN CASE
                        WHEN (params -> 'http_status')::text ~ '^[1-5][0-9]{2}$'
                        THEN (params -> 'http_status')::text
                    END
                END, 'missing'), 'calls', count(*)
                FROM calls WHERE purpose IN ('steps_judge', 'steps_cards') GROUP BY 2
                UNION ALL
                SELECT 'score_job', CASE
                    WHEN status IN ('pending', 'running', 'retrying', 'completed', 'failed_permanent') THEN status
                    ELSE 'other'
                END, 'jobs', count(*) FROM jobs GROUP BY 2
                UNION ALL
                SELECT 'score_attempt', CASE
                    WHEN status IN ('running', 'completed', 'failed', 'interrupted') THEN status ELSE 'other'
                END, 'attempts', count(*) FROM attempts GROUP BY 2
                UNION ALL
                SELECT 'score_attempt', 'all', 'queue_wait_retry_unavailable', count(*)
                FROM attempts WHERE attempt_no > 1
                UNION ALL
                SELECT 'feedback_reply', status, v.metric, count(*) FILTER (WHERE v.include)
                FROM replies
                CROSS JOIN LATERAL (VALUES
                    ('replies', true), ('payload_invalid', payload IS NULL),
                    ('payload_not_object', payload IS NOT NULL AND jsonb_typeof(payload) <> 'object')
                ) AS v(metric, include)
                GROUP BY status, v.metric
            ), output AS (
                SELECT section, grouping, metric, n, p50, p90, p95, maximum FROM summaries
                UNION ALL
                SELECT section, grouping, metric || '_missing', missing, NULL, NULL, NULL, NULL FROM summaries
                UNION ALL
                SELECT section, grouping, metric, n, NULL, NULL, NULL, NULL FROM counts
            )
            SELECT * FROM output
            ORDER BY section COLLATE "C", grouping COLLATE "C", metric COLLATE "C"
        LOOP
            IF item.n >= 5 AND item.p50 IS NOT NULL THEN
                RAISE NOTICE 'scoring-latency-census-read: tenant=% section=% group=% metric=% n=% '
                    'p50=% p90=% p95=% max=%',
                    tenant_label, item.section, item.grouping, item.metric, item.n,
                    round(item.p50::numeric, 3), round(item.p90::numeric, 3), round(item.p95::numeric, 3),
                    round(item.maximum::numeric, 3);
            ELSE
                RAISE NOTICE 'scoring-latency-census-read: tenant=% section=% group=% metric=% n=%',
                    tenant_label, item.section, item.grouping, item.metric, item.n;
            END IF;
        END LOOP;
    END LOOP;
    RAISE NOTICE 'scoring-latency-census-read: registered_tenants=%', tenants;
EXCEPTION
    WHEN SQLSTATE 'SLR02' THEN
        RAISE;
    WHEN undefined_table OR undefined_column THEN
        RAISE EXCEPTION 'scoring-latency-census-read: required schema missing';
    WHEN query_canceled THEN
        RAISE EXCEPTION USING ERRCODE = '57014', MESSAGE = 'scoring-latency-census-read: failed SQLSTATE 57014';
    WHEN OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'scoring-latency-census-read: failed SQLSTATE ' || SQLSTATE;
END $$;
ROLLBACK;
