-- Assistant cache diagnosis Q0-Q3. No request content, ids or arbitrary labels reach NOTICE.
-- Primary filter: tenant, assistant purpose/agent, and half-open last 30 days, before windows or JSON parsing.
-- llm_call_records can use its tenant index/prefix, but has no tenant/created_at index: old history may be scanned.
-- Window sorts partition by session or turn; no per-call correlated history scan. Predecessors stay in the window.
-- Q3 classifies window edit/write receipts from result.status/ok; only completed results need JSON parsing.
-- Tool lookups can use the tenant/session/turn index; failed/requested receipts have NULL results.
-- A non-NULL first_chunk_ms marks observed streamed calls; old rows and incomplete linkage are counted, excluded.
-- request_params is validated then converted to JSONB once; only prompt_messages[0].role survives projection.
-- Validation and conversion each parse the whole document, including unrelated text, using CPU and JSONB memory.
-- Model names pass the stated ASCII regex; every other grouping value is a fixed enum or numeric bucket.
-- Null cache usage is unreported, never relabelled a miss. Zero and positive usage have separate counters.
-- Hit-share numerator is cache_above_zero; denominator is calls. Percentiles print only for at least five values.
-- Unexpected JSON/database errors stop with fixed SQLSTATE text, never SQLERRM or row detail.
-- The transaction shell is repeated so each reviewed production read runs independently.
-- Run: deploy/aws/release_fast_lane.sh schema-one-shot-assistant-cache-census-read <sha>
-- Accepts 20261113_0001_call_metrics or 20261202_0001_query_indexes and the job constraint and dispatch revisions. No production write is performed.
BEGIN;
SET TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '300s';
SET LOCAL lock_timeout = '5s';
SET LOCAL TIME ZONE 'UTC';

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN (
                '20261113_0001_call_metrics', '20261202_0001_query_indexes',
                '20261209_0001_job_status_checks',
                '20261209_0002_job_attempt_rules',
                '20261209_0003_dispatch_summary',
                '20261217_0001_tryout_keys',
                '20261218_0001_result_per_run',
                '20261225_0001_queue_indexes'
            )) <> 1 FROM alembic_version) THEN
        RAISE EXCEPTION USING ERRCODE = 'ACR01',
            MESSAGE = 'alembic_version was not one of 20261113_0001_call_metrics, '
                || '20261202_0001_query_indexes, '
                || '20261209_0001_job_status_checks, '
                || '20261209_0002_job_attempt_rules, '
                || '20261209_0003_dispatch_summary, '
                || '20261217_0001_tryout_keys, '
                || '20261218_0001_result_per_run, '
                || '20261225_0001_queue_indexes before this one-shot';
    END IF;
EXCEPTION
    WHEN SQLSTATE 'ACR01' THEN
        RAISE;
    WHEN undefined_table OR undefined_column THEN
        RAISE EXCEPTION 'assistant-cache-census-read: required schema missing';
    WHEN query_canceled THEN
        RAISE EXCEPTION USING ERRCODE = '57014', MESSAGE = 'assistant-cache-census-read: failed SQLSTATE 57014';
    WHEN OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'assistant-cache-census-read: failed SQLSTATE ' || SQLSTATE;
END $$;

DO $$
DECLARE
    tenant text;
    tenant_label text;
    tenants integer := 0;
    window_end timestamptz := transaction_timestamp();
    window_start timestamptz := transaction_timestamp() - interval '30 days';
    required record;
    item record;
BEGIN
    FOR required IN
        SELECT t, c FROM (VALUES
            ('organizations', 'id'),
            ('tenant_public_profiles', 'tenant_id'),
            ('job_dispatch_summary', 'tenant_id'),
            ('llm_call_records', 'id tenant_id session_id assistant_turn_id step_index created_at purpose agent_type '
                || 'latency_ms cached_tokens prompt_tokens first_chunk_ms request_params model_id_served upstream_model'),
            ('candidate_workspace_tool_invocations', 'tenant_id session_id assistant_turn_id tool_name status result created_at')
        ) AS tables(t, columns)
        CROSS JOIN LATERAL unnest(string_to_array(columns, ' ')) AS c
    LOOP
        IF NOT EXISTS (
            SELECT 1 FROM pg_catalog.pg_attribute
            WHERE attrelid = to_regclass('public.' || required.t)
                AND attname = required.c AND attnum > 0 AND NOT attisdropped
        ) THEN
            RAISE EXCEPTION USING ERRCODE = 'ACR02', MESSAGE = 'assistant-cache-census-read: required schema missing';
        END IF;
    END LOOP;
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
            WITH cohort AS MATERIALIZED (
                SELECT id, session_id, assistant_turn_id, step_index, created_at, latency_ms,
                    cached_tokens, prompt_tokens, first_chunk_ms, model_id_served, upstream_model,
                    coalesce(session_id IS NOT NULL AND assistant_turn_id IS NOT NULL AND step_index >= 0 AND latency_ms >= 0,
                        false) AS linked
                FROM public.llm_call_records
                WHERE tenant_id = tenant AND created_at >= window_start AND created_at < window_end
                    AND purpose = 'candidate_workspace_assistant_turn' AND agent_type = 'assistant'
            ), ordered AS (
                SELECT c.*, lag(id) OVER calls AS previous_id, lag(created_at) OVER calls AS previous_end
                FROM cohort AS c
                WINDOW calls AS (PARTITION BY session_id ORDER BY created_at, id)
            ), selected AS MATERIALIZED (
                SELECT c.id, c.session_id, c.assistant_turn_id, c.step_index, c.created_at, c.cached_tokens, c.prompt_tokens,
                    c.model_id_served, c.upstream_model, c.previous_id,
                    CASE WHEN c.previous_id IS NOT NULL
                        THEN extract(epoch FROM (
                            c.created_at - c.latency_ms * interval '1 millisecond' - c.previous_end)) END AS gap,
                    p.value IS NULL AS params_invalid,
                    CASE WHEN p.value IS NULL THEN 'other'
                        WHEN jsonb_typeof(p.value -> 'prompt_messages') = 'array' THEN
                            CASE p.value #> '{prompt_messages,0,role}'
                                WHEN '"system"'::jsonb THEN 'system' WHEN '"user"'::jsonb THEN 'user'
                                ELSE CASE WHEN p.value #> '{prompt_messages,0,role}' IS NULL
                                    OR p.value #> '{prompt_messages,0,role}' = 'null'::jsonb THEN 'missing' ELSE 'other' END END
                        WHEN p.value -> 'prompt_messages' IS NULL OR p.value -> 'prompt_messages' = 'null'::jsonb THEN 'missing'
                        ELSE 'other' END AS role
                FROM ordered AS c
                JOIN public.llm_call_records AS r ON r.id = c.id AND r.tenant_id = tenant
                    AND r.created_at >= window_start AND r.created_at < window_end
                    AND r.purpose = 'candidate_workspace_assistant_turn' AND r.agent_type = 'assistant'
                    AND r.first_chunk_ms IS NOT NULL AND r.session_id IS NOT NULL AND r.assistant_turn_id IS NOT NULL
                    AND r.step_index >= 0 AND r.latency_ms >= 0
                CROSS JOIN LATERAL (
                    SELECT CASE WHEN pg_input_is_valid(r.request_params::text, 'jsonb')
                        THEN r.request_params::text::jsonb END AS value
                    OFFSET 0
                ) AS p
                WHERE c.first_chunk_ms IS NOT NULL AND c.linked
            ), bucketed AS MATERIALIZED (
                SELECT s.*,
                    CASE WHEN step_index = 0 THEN 'step_0' ELSE 'step_later' END AS step,
                    CASE WHEN previous_id IS NULL THEN 'no_previous'
                        WHEN gap < 0 THEN 'negative' WHEN gap < 15 THEN 'lt15' WHEN gap < 30 THEN '15_30'
                        WHEN gap < 60 THEN '30_60' WHEN gap < 120 THEN '60_120' WHEN gap < 300 THEN '120_300'
                        WHEN gap < 600 THEN '300_600' WHEN gap <= 1800 THEN '600_1800' ELSE 'gt1800' END AS gap_bucket
                FROM selected AS s
            ), last_steps AS (
                SELECT DISTINCT ON (session_id, assistant_turn_id, step_index)
                    session_id, assistant_turn_id, step_index, prompt_tokens
                FROM cohort WHERE session_id IS NOT NULL AND assistant_turn_id IS NOT NULL AND step_index >= 0
                ORDER BY session_id, assistant_turn_id, step_index, created_at DESC, id DESC
            ), turns AS (
                SELECT session_id, assistant_turn_id, min(created_at) AS first_call, bool_or(step_index = 0) AS has_step_zero
                FROM cohort WHERE session_id IS NOT NULL AND assistant_turn_id IS NOT NULL
                GROUP BY session_id, assistant_turn_id
            ), turn_links AS (
                SELECT session_id, assistant_turn_id,
                    lag(assistant_turn_id) OVER turns AS previous_turn, lag(has_step_zero) OVER turns AS previous_complete
                FROM turns
                WINDOW turns AS (PARTITION BY session_id ORDER BY first_call, assistant_turn_id)
            ), mutation_receipts AS MATERIALIZED (
                SELECT m.session_id, m.assistant_turn_id,
                    m.status = 'completed' AND parsed.value IS NULL AS result_invalid,
                    CASE WHEN m.status = 'failed' THEN 'failed'
                        WHEN m.status = 'completed' AND parsed.value -> 'status' = '"applied"'::jsonb THEN 'applied'
                        WHEN m.status = 'completed' AND parsed.value -> 'ok' = 'false'::jsonb THEN 'recovered_error'
                        ELSE 'other' END AS outcome
                FROM public.candidate_workspace_tool_invocations AS m
                CROSS JOIN LATERAL (
                    SELECT CASE WHEN m.status = 'completed' THEN
                        CASE WHEN pg_input_is_valid(m.result::text, 'jsonb') THEN m.result::text::jsonb END
                        END AS value
                    OFFSET 0
                ) AS parsed
                WHERE m.tenant_id = tenant AND m.created_at >= window_start AND m.created_at < window_end
                    AND m.tool_name COLLATE "C" IN ('write', 'edit')
            ), mutation_turns AS (
                SELECT session_id, assistant_turn_id, bool_or(outcome = 'applied') AS applied,
                    bool_or(outcome = 'other') AS unknown
                FROM mutation_receipts
                GROUP BY session_id, assistant_turn_id
            ), previous_effect AS (
                SELECT b.*,
                    CASE WHEN t.previous_turn IS NULL THEN 'no_previous'
                        WHEN NOT coalesce(t.previous_complete, false) THEN 'other'
                        WHEN m.applied THEN 'applied_mutation' WHEN m.unknown THEN 'other'
                        WHEN m.assistant_turn_id IS NOT NULL THEN 'only_failed_mutation' ELSE 'no_mutation' END AS effect
                FROM bucketed AS b
                LEFT JOIN turn_links AS t USING (session_id, assistant_turn_id)
                LEFT JOIN mutation_turns AS m ON m.session_id = b.session_id AND m.assistant_turn_id = t.previous_turn
                WHERE b.step_index = 0
            ), measurements AS (
                SELECT 'q1' AS section, concat_ws('__', step, gap_bucket) AS grouping, 'cached_tokens' AS metric,
                    CASE WHEN cached_tokens >= 0 THEN cached_tokens::numeric END AS value FROM bucketed
                UNION ALL
                SELECT 'q2_ratio', 'step_later', 'cached_to_previous_prompt',
                    CASE WHEN p.prompt_tokens > 0 AND b.cached_tokens >= 0 THEN b.cached_tokens::numeric / p.prompt_tokens END
                FROM bucketed AS b
                LEFT JOIN last_steps AS p ON p.session_id = b.session_id AND p.assistant_turn_id = b.assistant_turn_id
                    AND p.step_index = b.step_index - 1
                WHERE b.step_index >= 1
            ), summaries AS (
                SELECT section, grouping, metric, count(value) AS n, count(*) - count(value) AS missing,
                    percentile_cont(0.50) WITHIN GROUP (ORDER BY value) AS p50,
                    percentile_cont(0.90) WITHIN GROUP (ORDER BY value) AS p90,
                    percentile_cont(0.95) WITHIN GROUP (ORDER BY value) AS p95, max(value) AS maximum
                FROM measurements GROUP BY section, grouping, metric
            ), counts AS (
                SELECT 'selection' AS section, 'all' AS grouping, v.metric, v.n
                FROM (
                    SELECT count(*) AS calls, count(*) FILTER (WHERE first_chunk_ms IS NOT NULL AND linked) AS included,
                        count(*) FILTER (WHERE first_chunk_ms IS NULL) AS unobserved,
                        count(*) FILTER (WHERE first_chunk_ms IS NOT NULL AND NOT linked) AS unlinked
                    FROM cohort
                ) AS totals
                CROSS JOIN LATERAL (VALUES ('cohort_calls', calls), ('included_calls', included),
                    ('excluded_unobserved', unobserved), ('excluded_linkage', unlinked)) AS v(metric, n)
                UNION ALL
                SELECT 'selection', 'all', 'params_invalid', count(*) FILTER (WHERE params_invalid) FROM selected
                UNION ALL
                SELECT 'selection', 'all', 'mutation_result_invalid', count(*) FILTER (WHERE result_invalid)
                FROM mutation_receipts
                UNION ALL SELECT 'selection', 'all', 'window_days', 30
                UNION ALL
                SELECT 'q0_role', role, 'calls', count(*) FROM selected GROUP BY role
                UNION ALL
                SELECT 'q0_model', concat_ws('__', v.field, CASE
                    WHEN v.model COLLATE "C" ~ '^[A-Za-z0-9._/:-]{1,80}$' THEN v.model ELSE 'other' END), 'calls', count(*)
                FROM selected CROSS JOIN LATERAL (VALUES ('model_id_served', model_id_served), ('upstream_model', upstream_model))
                    AS v(field, model)
                GROUP BY v.field, CASE WHEN v.model COLLATE "C" ~ '^[A-Za-z0-9._/:-]{1,80}$' THEN v.model ELSE 'other' END
                UNION ALL
                SELECT 'q1', concat_ws('__', step, gap_bucket), v.metric, count(*) FILTER (WHERE v.include)
                FROM bucketed CROSS JOIN LATERAL (VALUES ('calls', true), ('cache_null', cached_tokens IS NULL),
                    ('cache_zero', cached_tokens = 0), ('cache_above_zero', cached_tokens > 0),
                    ('cache_other', cached_tokens < 0))
                    AS v(metric, include)
                GROUP BY step, gap_bucket, v.metric
                UNION ALL
                SELECT 'q2_hit_size', CASE WHEN cached_tokens < 4096 THEN '1_4095'
                    WHEN cached_tokens < 6000 THEN '4096_5999' WHEN cached_tokens < 8000 THEN '6000_7999'
                    WHEN cached_tokens < 12000 THEN '8000_11999' WHEN cached_tokens < 16000 THEN '12000_15999'
                    WHEN cached_tokens < 24000 THEN '16000_23999' ELSE '24000_plus' END, 'calls', count(*)
                FROM selected WHERE step_index = 0 AND cached_tokens > 0 GROUP BY 2
                UNION ALL
                SELECT 'q3', concat_ws('__', effect, gap_bucket), v.metric, count(*) FILTER (WHERE v.include)
                FROM previous_effect CROSS JOIN LATERAL (VALUES ('calls', true), ('cache_null', cached_tokens IS NULL),
                    ('cache_zero', cached_tokens = 0), ('cache_above_zero', cached_tokens > 0),
                    ('cache_other', cached_tokens < 0))
                    AS v(metric, include)
                GROUP BY effect, gap_bucket, v.metric
            ), output AS (
                SELECT section, grouping, metric, n, p50, p90, p95, maximum FROM summaries
                UNION ALL SELECT section, grouping, metric || '_missing', missing, NULL, NULL, NULL, NULL FROM summaries
                UNION ALL SELECT section, grouping, metric, n, NULL, NULL, NULL, NULL FROM counts
            )
            SELECT * FROM output ORDER BY section COLLATE "C", grouping COLLATE "C", metric COLLATE "C"
        LOOP
            IF item.n >= 5 AND item.p50 IS NOT NULL THEN
                RAISE NOTICE 'assistant-cache-census-read: tenant=% section=% group=% metric=% n=% p50=% p90=% p95=% max=%',
                    tenant_label, item.section, item.grouping, item.metric, item.n,
                    round(item.p50::numeric, 3), round(item.p90::numeric, 3), round(item.p95::numeric, 3),
                    round(item.maximum::numeric, 3);
            ELSE
                RAISE NOTICE 'assistant-cache-census-read: tenant=% section=% group=% metric=% n=%',
                    tenant_label, item.section, item.grouping, item.metric, item.n;
            END IF;
        END LOOP;
    END LOOP;
    RAISE NOTICE 'assistant-cache-census-read: tenant=all section=registry group=all metric=registered_tenants n=%', tenants;
EXCEPTION
    WHEN SQLSTATE 'ACR02' THEN
        RAISE;
    WHEN undefined_table OR undefined_column THEN
        RAISE EXCEPTION 'assistant-cache-census-read: required schema missing';
    WHEN query_canceled THEN
        RAISE EXCEPTION USING ERRCODE = '57014', MESSAGE = 'assistant-cache-census-read: failed SQLSTATE 57014';
    WHEN OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'assistant-cache-census-read: failed SQLSTATE ' || SQLSTATE;
END $$;
ROLLBACK;
