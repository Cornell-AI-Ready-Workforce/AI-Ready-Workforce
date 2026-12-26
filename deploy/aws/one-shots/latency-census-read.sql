-- NOTICE lines hold counts, percentiles, numeric sizes, printable tenant ids and fixed code names only.
-- Tenant tables are read tenant by tenant under forced RLS; only the shared registries and an isolated-plane
-- binding name tenants. A tenant id outside the printable pattern becomes unprintable; unknown names become other.
-- Cost: llm_call_records has a tenant_id index but no (tenant_id, created_at) index. Each tenant's history may be
-- scanned before the 30-day filter. Tool rows use only the tenant_id prefix of
-- (tenant_id, session_id, assistant_turn_id, step_index); their history may also be scanned before the filter.
-- Assistant response text is validated then parsed to extract usage once.
-- Only usage and validity flags survive stored_calls.
-- JSON reads: usage.completion_tokens_details.reasoning_tokens and usage.prompt_tokens_details.cached_tokens;
-- tool result.ok and result.error_code only. Argument JSON is measured with octet_length, never printed.
-- Tool results are validated, then converted to JSONB once per row, before either key is read. Both passes parse
-- the whole document. Compared with two json key scans, this builds JSONB trees and uses more temporary memory.
-- Only the two keys and validity flag survive projection; large read results still cost CPU and detoasting.
-- Invalid response bodies and tool results are counted. Any other
-- JSON data error stops the read with a fixed message and no row text; missing schema also has a fixed message.
-- Run: deploy/aws/release_fast_lane.sh schema-one-shot-latency-census-read <sha>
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
        RAISE EXCEPTION USING ERRCODE = 'LCR01',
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
    WHEN SQLSTATE 'LCR01' THEN
        RAISE;
    WHEN undefined_table OR undefined_column THEN
        RAISE EXCEPTION 'latency-census-read: required schema missing';
    WHEN query_canceled THEN
        RAISE EXCEPTION USING ERRCODE = '57014', MESSAGE = 'latency-census-read: failed SQLSTATE 57014';
    WHEN OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'latency-census-read: failed SQLSTATE ' || SQLSTATE;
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
    FOR required IN
        SELECT t, c FROM (VALUES
            ('organizations', 'id'),
            ('tenant_public_profiles', 'tenant_id'),
            ('job_dispatch_summary', 'tenant_id'),
            ('llm_call_records', 'tenant_id session_id assistant_turn_id step_index tool_invocation_id '
                || 'raw_response_body finish_reason latency_ms prompt_tokens completion_tokens created_at'),
            ('candidate_workspace_tool_invocations', 'invocation_id tenant_id session_id assistant_turn_id '
                || 'step_index tool_name status error_code arguments result created_at')
        ) AS tables(t, columns)
        CROSS JOIN LATERAL unnest(string_to_array(columns, ' ')) AS c
    LOOP
        IF NOT EXISTS (
            SELECT 1 FROM pg_catalog.pg_attribute
            WHERE attrelid = to_regclass('public.' || required.t)
                AND attname = required.c AND attnum > 0 AND NOT attisdropped
        ) THEN
            RAISE EXCEPTION USING ERRCODE = 'LCR02', MESSAGE = 'latency-census-read: required schema missing';
        END IF;
    END LOOP;
    RAISE NOTICE 'latency-census-read: window_start=% window_end=%', window_start, window_end;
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
            WITH error_labels AS (
                SELECT label, to_jsonb(label) AS json_value
                FROM unnest(ARRAY[
                    'stale_base_revision', 'base_revision_id_invalid', 'output_contract_violation',
                    'deck_contract_violation', 'write_file_no_op', 'changeset_arguments_invalid',
                    'summary_invalid', 'rationale_invalid', 'patch_file_invalid', 'patch_hunk_invalid',
                    'edit_change_invalid', 'write_file_invalid', 'write_content_invalid',
                    'artifact_type_invalid', 'artifact_title_invalid', 'artifact_selector_invalid',
                    'artifact_not_visible', 'read_range_invalid', 'glob_pattern_invalid', 'grep_query_invalid',
                    'grep_path_pattern_invalid', 'source_not_attached', 'assistant_changeset_prepare_failed',
                    'assistant_turn_tool_not_allowed', 'assistant_output_policy_violation',
                    'assistant_todo_invalid', 'assistant_question_invalid', 'shell_command_invalid'
                ]) AS codes(label)
            ), tool_results AS (
                SELECT invocation_id, session_id, assistant_turn_id, step_index, tool_name, status,
                    octet_length(arguments::text)::numeric AS bytes,
                    result IS NOT NULL AND parsed.value IS NULL AS result_invalid,
                    parsed.value -> 'ok' = 'false'::jsonb AS result_failed,
                    CASE WHEN error_code IS NOT NULL THEN to_jsonb(error_code)
                        ELSE parsed.value -> 'error_code'
                    END AS error_json
                FROM public.candidate_workspace_tool_invocations
                CROSS JOIN LATERAL (
                    SELECT CASE WHEN pg_input_is_valid(result::text, 'jsonb')
                        THEN result::text::jsonb END AS value
                    OFFSET 0
                ) AS parsed
                WHERE tenant_id = tenant AND created_at >= window_start AND created_at < window_end
            ), tools AS MATERIALIZED (
                SELECT invocation_id, session_id, assistant_turn_id, step_index, bytes, result_invalid,
                    CASE
                        WHEN tool_name IN (
                            'read', 'glob', 'grep', 'todo', 'shell', 'patch', 'edit', 'write', 'question'
                        ) THEN tool_name ELSE 'other'
                    END AS tool,
                    CASE
                        WHEN status = 'completed' AND result_failed THEN 'recovered_error'
                        WHEN status IN ('requested', 'completed', 'failed') THEN status
                        ELSE 'other'
                    END AS outcome,
                    coalesce(e.label, CASE
                        WHEN result_invalid THEN 'other'
                        WHEN r.error_json IS NULL OR r.error_json = 'null'::jsonb THEN 'none'
                        ELSE 'other'
                    END) AS error
                FROM tool_results AS r
                LEFT JOIN error_labels AS e ON e.json_value = r.error_json
            ), stored_calls AS MATERIALIZED (
                SELECT session_id, assistant_turn_id, step_index, tool_invocation_id,
                    finish_reason, latency_ms, prompt_tokens, completion_tokens,
                    NULLIF(raw_response_body, '') IS NOT NULL AS body_present,
                    parsed.body_valid,
                    CASE
                        WHEN parsed.body_valid
                        THEN raw_response_body::jsonb -> 'usage'
                    END AS usage
                FROM public.llm_call_records AS c
                CROSS JOIN LATERAL (
                    -- OFFSET prevents flattening from evaluating the validation twice.
                    SELECT pg_input_is_valid(NULLIF(c.raw_response_body, ''), 'jsonb') AS body_valid
                    OFFSET 0
                ) AS parsed
                WHERE tenant_id = tenant AND created_at >= window_start AND created_at < window_end
                    AND assistant_turn_id IS NOT NULL
            ), calls AS MATERIALIZED (
                SELECT c.session_id, c.assistant_turn_id, c.step_index, c.latency_ms,
                    c.prompt_tokens, c.completion_tokens, c.body_present, c.body_valid,
                    CASE
                        WHEN c.tool_invocation_id IS NULL THEN 'no_tool'
                        WHEN t.invocation_id IS NULL THEN 'unlinked_tool'
                        ELSE t.tool
                    END AS tool,
                    CASE WHEN jsonb_typeof(c.usage) = 'object' THEN c.usage END AS usage,
                    CASE
                        WHEN c.finish_reason IN (
                            'stop', 'length', 'tool_calls', 'function_call', 'content_filter',
                            'error', 'safety', 'recitation'
                        ) THEN c.finish_reason
                        WHEN c.finish_reason IS NULL THEN 'none'
                        ELSE 'other'
                    END AS finish
                FROM stored_calls AS c
                LEFT JOIN tools AS t ON t.invocation_id = c.tool_invocation_id
                    AND t.session_id = c.session_id AND t.assistant_turn_id = c.assistant_turn_id
            ), turns AS (
                SELECT session_id, assistant_turn_id, count(*)::numeric AS model_calls,
                    CASE WHEN count(step_index) = count(*) THEN count(DISTINCT step_index)::numeric END AS steps,
                    sum(latency_ms)::numeric AS latency
                FROM calls GROUP BY session_id, assistant_turn_id
            ), mutation_steps AS (
                SELECT session_id, assistant_turn_id, step_index, outcome,
                    max(step_index) OVER (PARTITION BY session_id, assistant_turn_id) AS last_step
                FROM tools WHERE tool IN ('write', 'edit', 'patch')
            ), mutation_turns AS (
                SELECT count(*) AS n,
                    bool_or(outcome IN ('failed', 'recovered_error') AND step_index < last_step) AS failed_before_last
                FROM mutation_steps GROUP BY session_id, assistant_turn_id
            ), measurements AS (
                SELECT 'assistant_turn' AS section, 'all' AS grouping, v.metric, v.value
                FROM turns
                CROSS JOIN LATERAL (VALUES
                    ('model_steps', steps), ('model_calls', model_calls), ('call_latency_ms', latency)
                ) AS v(metric, value)
                UNION ALL
                SELECT 'assistant_call', 'tool_' || tool, v.metric, v.value
                FROM calls
                CROSS JOIN LATERAL (VALUES
                    ('latency_ms', CASE WHEN latency_ms >= 0 THEN latency_ms::numeric END),
                    ('prompt_tokens', CASE WHEN prompt_tokens >= 0 THEN prompt_tokens::numeric END),
                    ('completion_tokens', CASE WHEN completion_tokens >= 0 THEN completion_tokens::numeric END),
                    ('completion_tokens_per_second', CASE
                        WHEN latency_ms > 0 AND completion_tokens >= 0
                        THEN completion_tokens::numeric * 1000 / latency_ms
                    END),
                    ('reasoning_tokens', CASE
                        WHEN jsonb_typeof(usage #> '{completion_tokens_details,reasoning_tokens}') = 'number' THEN CASE
                            WHEN (usage #> '{completion_tokens_details,reasoning_tokens}')::text ~ '^[0-9]{1,18}$'
                            THEN (usage #> '{completion_tokens_details,reasoning_tokens}')::text::numeric
                        END
                    END),
                    ('cached_tokens', CASE
                        WHEN jsonb_typeof(usage #> '{prompt_tokens_details,cached_tokens}') = 'number' THEN CASE
                            WHEN (usage #> '{prompt_tokens_details,cached_tokens}')::text ~ '^[0-9]{1,18}$'
                            THEN (usage #> '{prompt_tokens_details,cached_tokens}')::text::numeric
                        END
                    END)
                ) AS v(metric, value)
                UNION ALL
                SELECT 'tool_arguments', tool, 'bytes', bytes
                FROM tools WHERE tool IN ('write', 'edit', 'patch')
            ), summaries AS (
                SELECT section, grouping, metric, count(value) AS n, count(*) - count(value) AS missing,
                    percentile_cont(0.50) WITHIN GROUP (ORDER BY value) AS p50,
                    percentile_cont(0.90) WITHIN GROUP (ORDER BY value) AS p90,
                    percentile_cont(0.95) WITHIN GROUP (ORDER BY value) AS p95,
                    max(value) AS maximum
                FROM measurements GROUP BY section, grouping, metric
            ), counts AS (
                SELECT 'assistant_turn' AS section, 'all' AS grouping, 'turns' AS metric, count(*) AS n FROM turns
                UNION ALL
                SELECT 'assistant_call', 'tool_' || tool, v.metric, count(*) FILTER (WHERE v.include)
                FROM calls
                CROSS JOIN LATERAL (VALUES
                    ('calls', true),
                    ('body_present', body_present),
                    ('body_invalid', body_present AND NOT body_valid),
                    ('usage_parsed', usage IS NOT NULL),
                    ('reasoning_tokens_zero',
                        usage #> '{completion_tokens_details,reasoning_tokens}' = '0'::jsonb),
                    ('cached_field_present', jsonb_typeof(usage #> '{prompt_tokens_details,cached_tokens}') = 'number'),
                    ('cached_field_null', jsonb_typeof(usage #> '{prompt_tokens_details,cached_tokens}') = 'null')
                ) AS v(metric, include)
                GROUP BY tool, v.metric
                UNION ALL
                SELECT 'assistant_finish', finish, 'calls', count(*) FROM calls GROUP BY finish
                UNION ALL
                SELECT 'tool', tool, 'invocations', count(*) FROM tools GROUP BY tool
                UNION ALL
                SELECT 'tool', tool, 'result_invalid', count(*) FILTER (WHERE result_invalid)
                FROM tools GROUP BY tool
                UNION ALL
                SELECT 'tool_outcome', tool || '_' || outcome || '_' || error, 'invocations', count(*)
                FROM tools GROUP BY tool, outcome, error
                UNION ALL
                SELECT 'mutation_turn', 'all', v.metric, count(*) FILTER (WHERE v.include)
                FROM mutation_turns
                CROSS JOIN LATERAL (VALUES
                    ('multiple', n > 1), ('failed_before_last', n > 1 AND failed_before_last)
                ) AS v(metric, include)
                GROUP BY v.metric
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
                RAISE NOTICE 'latency-census-read: tenant=% section=% group=% metric=% n=% p50=% p90=% p95=% max=%',
                    tenant_label, item.section, item.grouping, item.metric, item.n,
                    round(item.p50::numeric, 3), round(item.p90::numeric, 3), round(item.p95::numeric, 3),
                    round(item.maximum::numeric, 3);
            ELSE
                RAISE NOTICE 'latency-census-read: tenant=% section=% group=% metric=% n=%',
                    tenant_label, item.section, item.grouping, item.metric, item.n;
            END IF;
        END LOOP;
    END LOOP;
    RAISE NOTICE 'latency-census-read: registered_tenants=%', tenants;
EXCEPTION
    WHEN SQLSTATE 'LCR02' THEN
        RAISE;
    WHEN undefined_table OR undefined_column THEN
        RAISE EXCEPTION 'latency-census-read: required schema missing';
    WHEN query_canceled THEN
        RAISE EXCEPTION USING ERRCODE = '57014', MESSAGE = 'latency-census-read: failed SQLSTATE 57014';
    WHEN OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'latency-census-read: failed SQLSTATE ' || SQLSTATE;
END $$;
ROLLBACK;
