-- Edit/write receipt diagnosis. NOTICEs contain only counts, tenant labels and fixed enums/buckets.
-- Primary cohort: edit/write requests in the half-open last 30 days; only completed receipts are expanded.
-- Tool index: (tenant_id, session_id, assistant_turn_id, step_index); only its tenant prefix bounds the cohort.
-- Historical reads can use its tenant/session prefix for cohort sessions; grep can use tenant/session/turn.
-- Earlier reads deliberately have no 30-day lower bound: the same base may have been read before the window.
-- Revision/artifact joins use their primary/tenant keys, with session and tenant equality; never read content.
-- Every argument/result document is validated then converted to JSONB once, before accessing any key.
-- This parses the whole document twice, including unrelated text; it costs CPU, detoasting and JSONB memory.
-- Retained keys: arguments.changes/files; entry path/base_revision_id/operations/base_content_hash/old_text/
-- new_text/content/staged_output_id; result.status/ok/error_code; historical read result.revision_id only.
-- Paths/ids only join inside SQL. Only UTF-8 old_text lengths survive, never text, paths, ids or hashes.
-- Invalid JSONB, invalid collections and skipped statuses are counted; malformed collections retain one sentinel.
-- Collections outside compiler limits (edit 1..100, write 1..16) are not expanded.
-- Unexpected errors stop with a fixed message and SQLSTATE, never SQLERRM or row detail.
-- The transaction shell is repeated so each reviewed production read runs independently.
-- Run: deploy/aws/release_fast_lane.sh schema-one-shot-edit-failure-census-read <sha>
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
        RAISE EXCEPTION USING ERRCODE = 'EFR01',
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
    WHEN SQLSTATE 'EFR01' THEN
        RAISE;
    WHEN undefined_table OR undefined_column THEN
        RAISE EXCEPTION 'edit-failure-census-read: required schema missing';
    WHEN query_canceled THEN
        RAISE EXCEPTION USING ERRCODE = '57014', MESSAGE = 'edit-failure-census-read: failed SQLSTATE 57014';
    WHEN OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'edit-failure-census-read: failed SQLSTATE ' || SQLSTATE;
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
            ('candidate_workspace_tool_invocations', 'invocation_id tenant_id session_id assistant_turn_id '
                || 'step_index tool_name status arguments result created_at completed_at'),
            ('candidate_workspace_artifact_revisions', 'revision_id tenant_id session_id artifact_id format'),
            ('candidate_workspace_artifacts', 'artifact_id tenant_id session_id status')
        ) AS tables(t, columns)
        CROSS JOIN LATERAL unnest(string_to_array(columns, ' ')) AS c
    LOOP
        IF NOT EXISTS (
            SELECT 1 FROM pg_catalog.pg_attribute
            WHERE attrelid = to_regclass('public.' || required.t)
                AND attname = required.c AND attnum > 0 AND NOT attisdropped
        ) THEN
            RAISE EXCEPTION USING ERRCODE = 'EFR02', MESSAGE = 'edit-failure-census-read: required schema missing';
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
            WITH error_labels AS (
                SELECT label, to_jsonb(label) AS value FROM unnest(ARRAY[
                    'artifact_content_not_document', 'artifact_content_not_text', 'artifact_content_too_large',
                    'artifact_not_visible', 'artifact_path_ambiguous', 'artifact_path_exists',
                    'artifact_path_invalid', 'artifact_path_not_found', 'artifact_read_only',
                    'artifact_selector_invalid', 'artifact_title_invalid', 'artifact_type_invalid',
                    'assistant_changeset_prepare_failed', 'assistant_output_policy_violation', 'assistant_question_invalid',
                    'assistant_todo_invalid', 'assistant_turn_tool_not_allowed', 'base_content_hash_invalid',
                    'base_revision_id_invalid', 'binary_envelope_invalid', 'changeset_arguments_invalid',
                    'changeset_content_too_large', 'changeset_files_too_many', 'deck_artifact_type',
                    'deck_contract_violation', 'document_block_id_duplicate', 'document_block_not_found',
                    'document_block_read_only', 'document_block_unsupported', 'document_content_required',
                    'document_invalid', 'document_operation_invalid', 'document_operation_schema_invalid',
                    'document_presentation_invalid', 'document_presentation_unsupported', 'document_range_invalid',
                    'document_read_only', 'document_transaction_no_op', 'duplicate_artifact_path',
                    'duplicate_edit_change', 'edit_change_invalid', 'edit_change_no_op',
                    'edit_changes_invalid', 'edit_file_no_op', 'edit_replace_all_invalid',
                    'edit_text_ambiguous', 'edit_text_not_found', 'email_draft_headers_invalid',
                    'existing_artifact_type_mismatch', 'format_unknown', 'glob_pattern_invalid',
                    'grep_path_pattern_invalid', 'grep_query_invalid', 'new_artifact_base_revision_forbidden',
                    'output_artifact_type', 'output_contract_violation', 'patch_anchor_mismatch',
                    'patch_file_invalid', 'patch_hunk_invalid', 'profile_unknown',
                    'rationale_invalid', 'read_range_invalid', 'source_html_invalid',
                    'source_not_attached', 'staged_output_base_revision_forbidden', 'staged_output_id_invalid',
                    'staged_output_integrity_invalid', 'staged_output_metadata_invalid', 'staged_output_not_staged',
                    'staged_output_not_visible', 'stale_base_revision', 'summary_invalid',
                    'supersede_pending_invalid', 'write_content_invalid', 'write_email_headers_forbidden',
                    'write_email_headers_invalid', 'write_file_invalid', 'write_file_no_op',
                    'write_file_source_invalid', 'write_files_invalid'
                ]) AS codes(label)
            ), cohort AS MATERIALIZED (
                SELECT invocation_id, session_id, assistant_turn_id, step_index, tool_name, status, created_at
                FROM public.candidate_workspace_tool_invocations
                WHERE tenant_id = tenant AND created_at >= window_start AND created_at < window_end
                    AND tool_name COLLATE "C" IN ('edit', 'write')
            ), mutations AS MATERIALIZED (
                SELECT c.invocation_id, c.session_id, c.assistant_turn_id, c.step_index, c.tool_name, c.created_at,
                    a.value IS NULL AS arguments_invalid, r.value IS NULL AS result_invalid,
                    CASE c.tool_name WHEN 'edit' THEN a.value -> 'changes' ELSE a.value -> 'files' END AS collection,
                    CASE WHEN r.value -> 'status' = '"applied"'::jsonb THEN 'applied'
                        WHEN r.value -> 'ok' = 'false'::jsonb THEN 'recovered_error' ELSE 'other' END AS outcome,
                    coalesce(e.label, CASE WHEN r.value IS NULL THEN 'other'
                        WHEN r.value -> 'error_code' IS NULL OR r.value -> 'error_code' = 'null'::jsonb THEN 'none'
                        ELSE 'other' END) AS error
                FROM cohort AS c
                JOIN public.candidate_workspace_tool_invocations AS receipt ON receipt.invocation_id = c.invocation_id
                    AND receipt.tenant_id = tenant AND receipt.created_at >= window_start AND receipt.created_at < window_end
                    AND receipt.tool_name COLLATE "C" IN ('edit', 'write') AND receipt.status = 'completed'
                CROSS JOIN LATERAL (
                    SELECT CASE WHEN pg_input_is_valid(receipt.arguments::text, 'jsonb')
                        THEN receipt.arguments::text::jsonb END AS value
                    OFFSET 0
                ) AS a
                CROSS JOIN LATERAL (
                    SELECT CASE WHEN pg_input_is_valid(receipt.result::text, 'jsonb')
                        THEN receipt.result::text::jsonb END AS value
                    OFFSET 0
                ) AS r
                LEFT JOIN error_labels AS e ON e.value = r.value -> 'error_code'
                WHERE c.status = 'completed'
            ), collections AS MATERIALIZED (
                SELECT m.*, CASE WHEN jsonb_typeof(collection) = 'array' THEN
                    jsonb_array_length(collection) BETWEEN 1 AND CASE tool_name WHEN 'edit' THEN 100 ELSE 16 END
                    ELSE false END AS entries_valid
                FROM mutations AS m
            ), expanded AS (
                SELECT m.invocation_id, m.session_id, m.assistant_turn_id, m.step_index,
                    m.tool_name, m.created_at, m.outcome, m.error, e.ordinality,
                    CASE WHEN jsonb_typeof(e.value) <> 'object' THEN 'neither'
                        WHEN e.value ? 'operations' OR e.value ? 'base_content_hash' THEN 'operations'
                        WHEN e.value ? 'old_text' OR e.value ? 'new_text' THEN 'text'
                        WHEN e.value ? 'content' THEN 'content'
                        WHEN e.value ? 'staged_output_id' THEN 'staged' ELSE 'neither' END AS mode,
                    coalesce(e.value ? 'base_revision_id' AND e.value -> 'base_revision_id' <> 'null'::jsonb,
                        false) AS base_present,
                    CASE WHEN jsonb_typeof(e.value -> 'old_text') = 'string'
                        THEN octet_length(e.value ->> 'old_text') END AS old_bytes,
                    CASE WHEN jsonb_typeof(e.value -> 'path') = 'string' THEN e.value ->> 'path' END AS path,
                    CASE WHEN jsonb_typeof(e.value -> 'base_revision_id') = 'string'
                        THEN e.value ->> 'base_revision_id' END AS base
                FROM collections AS m
                CROSS JOIN LATERAL jsonb_array_elements(
                    CASE WHEN entries_valid THEN collection ELSE '[null]'::jsonb END
                ) WITH ORDINALITY AS e(value, ordinality)
            ), entries AS MATERIALIZED (
                SELECT e.*, count(*) OVER (PARTITION BY invocation_id, path COLLATE "C") AS path_entries
                FROM expanded AS e
            ), read_receipts AS MATERIALIZED (
                SELECT r.session_id, r.assistant_turn_id, r.step_index, r.completed_at, r.result
                FROM public.candidate_workspace_tool_invocations AS r
                JOIN (SELECT DISTINCT session_id FROM mutations) AS sessions USING (session_id)
                WHERE r.tenant_id = tenant AND r.created_at < window_end AND r.status = 'completed' AND r.tool_name = 'read'
            ), read_results AS MATERIALIZED (
                SELECT r.session_id, r.assistant_turn_id, r.step_index, r.completed_at AS available_at,
                    parsed.value IS NULL AS result_invalid,
                    CASE WHEN jsonb_typeof(parsed.value -> 'revision_id') = 'string'
                        THEN parsed.value ->> 'revision_id' END AS revision_id
                FROM read_receipts AS r
                CROSS JOIN LATERAL (
                    SELECT CASE WHEN pg_input_is_valid(r.result::text, 'jsonb') THEN r.result::text::jsonb END AS value
                    OFFSET 0
                ) AS parsed
            ), read_matches AS (
                SELECT e.invocation_id, e.ordinality,
                    bool_or(r.assistant_turn_id = e.assistant_turn_id AND r.step_index < e.step_index) AS this_turn,
                    bool_or(r.assistant_turn_id <> e.assistant_turn_id AND r.available_at < e.created_at) AS carried
                FROM entries AS e
                LEFT JOIN read_results AS r ON r.session_id = e.session_id AND r.revision_id = e.base
                    AND r.available_at <= e.created_at
                GROUP BY e.invocation_id, e.ordinality
            ), greps AS (
                SELECT g.session_id, g.assistant_turn_id, min(g.step_index) AS first_step
                FROM public.candidate_workspace_tool_invocations AS g
                JOIN (SELECT DISTINCT session_id, assistant_turn_id FROM mutations) AS turns
                    USING (session_id, assistant_turn_id)
                WHERE g.tenant_id = tenant AND g.created_at < window_end AND g.tool_name = 'grep' AND g.status = 'completed'
                GROUP BY g.session_id, g.assistant_turn_id
            ), dimensions AS (
                SELECT e.invocation_id, e.tool_name, e.outcome, e.error,
                    e.mode,
                    CASE WHEN NOT e.base_present
                            THEN 'no_base'
                        WHEN r.revision_id IS NULL THEN 'unresolved'
                        WHEN r.format COLLATE "C" IN ('text', 'csv', 'json', 'workbook', 'html_text', 'binary', 'document_v1',
                            'deck_html_v1', 'output_html_v1', 'source_html_v1', 'purged_unknown') THEN r.format
                        ELSE 'other' END AS target_format,
                    CASE WHEN a.status COLLATE "C" IN ('active', 'read_only', 'source', 'generated_evidence') THEN a.status
                        ELSE 'other' END AS target_status,
                    CASE WHEN reads.this_turn THEN 'this_turn' WHEN reads.carried THEN 'carried' ELSE 'none' END AS read_of_base,
                    CASE WHEN g.first_step < e.step_index THEN 'true' ELSE 'false' END AS grep_before,
                    CASE WHEN e.path IS NULL THEN 'other' WHEN e.path_entries = 1 THEN '1' ELSE '2_plus' END AS entries_for_path,
                    CASE WHEN e.old_bytes IS NULL THEN 'other' WHEN e.old_bytes = 0 THEN '0'
                        WHEN e.old_bytes < 100 THEN '1_99' WHEN e.old_bytes < 1000 THEN '100_999'
                        WHEN e.old_bytes < 10000 THEN '1000_9999' ELSE '10000_plus' END AS old_text_bytes,
                    CASE WHEN e.created_at < timestamptz '2026-11-04 00:00:00+00' THEN 'before_20261104'
                        WHEN e.created_at < timestamptz '2026-11-11 00:00:00+00' THEN '20261104_20261110'
                        ELSE 'on_or_after_20261111' END AS period
                FROM entries AS e
                LEFT JOIN public.candidate_workspace_artifact_revisions AS r ON r.revision_id = e.base
                    AND r.tenant_id = tenant AND r.session_id = e.session_id
                LEFT JOIN public.candidate_workspace_artifacts AS a ON a.artifact_id = r.artifact_id
                    AND a.tenant_id = tenant AND a.session_id = e.session_id
                LEFT JOIN read_matches AS reads USING (invocation_id, ordinality)
                LEFT JOIN greps AS g ON g.session_id = e.session_id AND g.assistant_turn_id = e.assistant_turn_id
            ), counts AS (
                SELECT 'mutation' AS section, concat_ws('__', tool_name, outcome, error, mode, target_format,
                    target_status, read_of_base, grep_before, entries_for_path, old_text_bytes, period) AS grouping,
                    'invocations' AS metric, count(DISTINCT invocation_id) AS n
                FROM dimensions GROUP BY tool_name, outcome, error, mode, target_format, target_status,
                    read_of_base, grep_before, entries_for_path, old_text_bytes, period
                UNION ALL
                SELECT 'outcome', concat_ws('__', c.tool_name,
                    CASE WHEN c.status COLLATE "C" IN ('requested', 'failed') THEN c.status
                        ELSE coalesce(m.outcome, 'other') END), 'invocations', count(*)
                FROM cohort AS c LEFT JOIN mutations AS m USING (invocation_id) GROUP BY 2
                UNION ALL
                SELECT 'selection', tool_name, v.metric, count(*) FILTER (WHERE v.include)
                FROM cohort CROSS JOIN LATERAL (VALUES ('invocations', true), ('not_completed', status <> 'completed'))
                    AS v(metric, include) GROUP BY tool_name, v.metric
                UNION ALL
                SELECT 'selection', tool_name, v.metric, count(*) FILTER (WHERE v.include)
                FROM collections CROSS JOIN LATERAL (VALUES ('arguments_invalid', arguments_invalid),
                    ('result_invalid', result_invalid), ('entries_invalid', NOT entries_valid)) AS v(metric, include)
                GROUP BY tool_name, v.metric
                UNION ALL
                SELECT 'selection', 'read', 'result_invalid', count(*) FILTER (WHERE result_invalid) FROM read_results
                UNION ALL
                SELECT 'selection', 'all', 'window_days', 30
            )
            SELECT section, grouping, metric, n
            FROM counts ORDER BY section COLLATE "C", grouping COLLATE "C", metric COLLATE "C"
        LOOP
            RAISE NOTICE 'edit-failure-census-read: tenant=% section=% group=% metric=% n=%',
                tenant_label, item.section, item.grouping, item.metric, item.n;
        END LOOP;
    END LOOP;
    RAISE NOTICE 'edit-failure-census-read: tenant=all section=registry group=all metric=registered_tenants n=%', tenants;
EXCEPTION
    WHEN SQLSTATE 'EFR02' THEN
        RAISE;
    WHEN undefined_table OR undefined_column THEN
        RAISE EXCEPTION 'edit-failure-census-read: required schema missing';
    WHEN query_canceled THEN
        RAISE EXCEPTION USING ERRCODE = '57014', MESSAGE = 'edit-failure-census-read: failed SQLSTATE 57014';
    WHEN OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'edit-failure-census-read: failed SQLSTATE ' || SQLSTATE;
END $$;
ROLLBACK;
