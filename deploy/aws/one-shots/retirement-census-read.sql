-- Retirement census (#523): read-only, counts only, under forced RLS. Run only on the owner's word.
-- Accepts 20261111_0001_judge_checkpoints, 20261115_0001_score_promotions, 20261113_0001_call_metrics,
-- or 20261202_0001_query_indexes and the job constraint and dispatch revisions. Ends in ROLLBACK.
-- C1: frozen candidate-visible deck with a Python-truthy deliverable and no output slot, by status and preview.
-- C1b: any frozen candidate-visible deck material, including seeded decks without a deliverable or with output slots.
-- Either the session marker or a linked participant marker makes a session a preview.
-- An output slot requires a string with non-whitespace text; deck deliverables use Python truthiness by JSON type.
-- Output-slot metadata suppresses decks without parsing HTML. Invalid profile HTML cannot reach a deck write.
-- The only stored JSON read is sessions.instrument_snapshot. Exclude an entire snapshot with a literal
-- backslash-u0000 escape before parsing, as lifecycle-census-read.sql does; report the exclusion count separately.
-- Wrong snapshot shapes do not select a deck. Ignore malformed material entries and count valid siblings even
-- where the live helper would raise: this deliberately over-counts, the safe direction. Multiple decks count once.
-- C2: both stored error_code columns, one count per declared moves_* code plus other. All 14 declarations are
-- included to enforce the N8 drift contract, including the four that still have live raise sites at this base.
-- C3: lab_import runs by fixed status; completed current non-preview moves_v1 results, as the import requires.
-- These totals cover registered tenants only. No tenant, row id, JSON, stored status or unknown code is printed.
-- Planner estimates cover all tenants, including unregistered tenants; -1 means never analyzed. Estimates can be stale.
BEGIN;
SET TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '300s';
SET LOCAL lock_timeout = '5s';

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
        RAISE EXCEPTION USING ERRCODE = 'RCR01',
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
    -- Both DO blocks need their own handler, as in library-org-read.sql.
    WHEN SQLSTATE 'RCR01' THEN
        RAISE;
    WHEN lock_not_available THEN
        RAISE EXCEPTION USING ERRCODE = '55P03', MESSAGE = 'retirement-census-read: failed: SQLSTATE 55P03 lock_not_available; nothing read';
    WHEN query_canceled THEN
        RAISE EXCEPTION USING ERRCODE = '57014', MESSAGE = 'retirement-census-read: failed: SQLSTATE 57014 query_canceled; nothing read';
    WHEN deadlock_detected THEN
        RAISE EXCEPTION USING ERRCODE = '40P01', MESSAGE = 'retirement-census-read: failed: SQLSTATE 40P01 deadlock_detected; nothing read';
    WHEN OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'retirement-census-read: failed: SQLSTATE ' || SQLSTATE
            || ' other; nothing read';
END $$;

DO $$
DECLARE
    moves_codes text[] := ARRAY[
        'moves_af_explanation_invalid', 'moves_af_level_invalid',
        'moves_attribution_document_scope_invalid', 'moves_attribution_evidence_invalid',
        'moves_classifier_evidence_invalid', 'moves_condition_coverage_invalid',
        'moves_deliverables_evidence_invalid', 'moves_duplicate_json_key',
        'moves_evidence_order_ambiguous', 'moves_evidence_order_missing',
        'moves_judge_evidence_invalid', 'moves_prior_candidate_mismatch',
        'moves_revision_parent_missing', 'moves_settling_source_missing'];
    session_statuses text[] := ARRAY['active', 'scored', 'submitted', 'void', 'other'];
    run_statuses text[] := ARRAY['completed', 'running', 'failed', 'other'];
    totals jsonb := '{}';
    tenant text;
    item record;
    preview text;
    status_label text;
    table_label text;
    code_label text;
    estimate bigint;
    label text;
    labels text[] := '{}';
    nul text := E'\\u0000';
BEGIN
    -- Registered tenants, exactly as lifecycle-census-read.sql; UNION prevents duplicate counts.
    FOR tenant IN SELECT id FROM public.organizations UNION SELECT tenant_id FROM public.tenant_public_profiles
            UNION SELECT tenant_id FROM public.job_dispatch_summary UNION SELECT bound FROM (
            SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '') AS bound) AS b
            WHERE bound IS NOT NULL ORDER BY 1 LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        FOR item IN
            WITH snapshots AS MATERIALIZED (
                -- CASE is an evaluation barrier: no JSON operator sees a nul-escaped document.
                SELECT s.id, s.status, s.is_preview OR EXISTS (
                    SELECT 1 FROM public.assessment_participants AS p
                    WHERE p.tenant_id = tenant AND p.session_id = s.id AND p.is_preview) AS is_preview,
                    CASE WHEN strpos(s.instrument_snapshot::text, nul) > 0 THEN '{}'::json
                        ELSE s.instrument_snapshot END AS snapshot
                FROM public.sessions AS s WHERE s.tenant_id = tenant
            ), materials AS MATERIALIZED (
                SELECT s.status, s.is_preview,
                    CASE WHEN json_typeof(s.snapshot #> '{pack,materials}') = 'array'
                        THEN s.snapshot #> '{pack,materials}' ELSE '[]'::json END AS items
                FROM snapshots AS s
            )
            SELECT 'deck_sessions ' || CASE WHEN s.is_preview THEN 'preview' ELSE 'non-preview' END || ' ' ||
                    CASE WHEN s.status = ANY(session_statuses) THEN s.status ELSE 'other' END AS label,
                    count(*) AS n
                FROM materials AS s
                WHERE EXISTS (SELECT 1 FROM json_array_elements(s.items) AS m(value)
                    WHERE json_typeof(m.value) = 'object' AND json_typeof(m.value -> 'metadata') = 'object'
                        AND json_typeof(m.value #> '{metadata,candidate_visible}') = 'boolean'
                        AND m.value #>> '{metadata,candidate_visible}' = 'true'
                        AND m.value #>> '{metadata,content_mode}' = 'deck_html_v1'
                        AND CASE json_typeof(m.value #> '{metadata,deliverable}')
                            WHEN 'boolean' THEN m.value #>> '{metadata,deliverable}' = 'true'
                            WHEN 'number' THEN (m.value #>> '{metadata,deliverable}')::numeric <> 0
                            WHEN 'string' THEN m.value #>> '{metadata,deliverable}' <> ''
                            WHEN 'array' THEN json_array_length(m.value #> '{metadata,deliverable}') > 0
                            WHEN 'object' THEN EXISTS (
                                SELECT 1 FROM json_object_keys(m.value #> '{metadata,deliverable}'))
                            ELSE false END)
                AND NOT EXISTS (SELECT 1 FROM json_array_elements(s.items) AS m(value)
                    WHERE json_typeof(m.value) = 'object' AND json_typeof(m.value -> 'metadata') = 'object'
                        AND json_typeof(m.value #> '{metadata,candidate_visible}') = 'boolean'
                        AND m.value #>> '{metadata,candidate_visible}' = 'true'
                        AND m.value #>> '{metadata,content_mode}' = 'output_html_v1'
                        AND json_typeof(m.value #> '{metadata,deliverable}') = 'string'
                        -- Python str.strip whitespace; independent of the database locale.
                        AND btrim(m.value #>> '{metadata,deliverable}',
                            E'\u0009\u000a\u000b\u000c\u000d\u001c\u001d\u001e\u001f\u0020\u0085\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000') <> '')
                GROUP BY 1
            UNION ALL
            -- C1b repeats the visibility predicate because it omits C1's deliverable and output-slot restrictions.
            SELECT 'deck_material_sessions ' || CASE WHEN s.is_preview THEN 'preview' ELSE 'non-preview' END || ' ' ||
                    CASE WHEN s.status = ANY(session_statuses) THEN s.status ELSE 'other' END, count(*)
                FROM materials AS s WHERE EXISTS (SELECT 1 FROM json_array_elements(s.items) AS m(value)
                    WHERE json_typeof(m.value) = 'object' AND json_typeof(m.value -> 'metadata') = 'object'
                        AND json_typeof(m.value #> '{metadata,candidate_visible}') = 'boolean'
                        AND m.value #>> '{metadata,candidate_visible}' = 'true'
                        AND m.value #>> '{metadata,content_mode}' = 'deck_html_v1')
                GROUP BY 1
            UNION ALL
            SELECT 'excluded_snapshot_nul', count(*) FROM public.sessions AS s
                WHERE s.tenant_id = tenant AND strpos(s.instrument_snapshot::text, nul) > 0
            UNION ALL
            SELECT 'job_runs ' || CASE WHEN j.error_code = ANY(moves_codes) THEN j.error_code ELSE 'other' END,
                    count(*) FROM public.job_runs AS j
                WHERE j.tenant_id = tenant AND left(j.error_code, 6) = 'moves_' GROUP BY 1
            UNION ALL
            SELECT 'job_attempts ' || CASE WHEN j.error_code = ANY(moves_codes) THEN j.error_code ELSE 'other' END,
                    count(*) FROM public.job_attempts AS j
                WHERE j.tenant_id = tenant AND left(j.error_code, 6) = 'moves_' GROUP BY 1
            UNION ALL
            SELECT 'lab_import_runs ' || CASE WHEN r.status = ANY(run_statuses) THEN r.status ELSE 'other' END,
                    count(*) FROM public.score_runs AS r
                WHERE r.tenant_id = tenant AND r.mode = 'lab_import' GROUP BY 1
            UNION ALL
            SELECT 'served_moves_v1_results', count(*) FROM public.score_results AS r
                JOIN public.score_runs AS ru ON ru.tenant_id = r.tenant_id AND ru.id = r.score_run_id
                JOIN snapshots AS s ON s.id = ru.session_id
                WHERE r.tenant_id = tenant AND r.scoring_protocol = 'moves_v1'
                    AND ru.is_current AND ru.status = 'completed' AND NOT s.is_preview
        LOOP
            totals := jsonb_set(totals, ARRAY[item.label],
                to_jsonb(COALESCE((totals ->> item.label)::bigint, 0) + item.n));
        END LOOP;
    END LOOP;

    -- Enumerate labels from literals only, never from stored values or the accumulated keys.
    FOREACH preview IN ARRAY ARRAY['non-preview', 'preview'] LOOP
        FOREACH status_label IN ARRAY session_statuses LOOP
            labels := array_append(labels, 'deck_sessions ' || preview || ' ' || status_label);
        END LOOP;
    END LOOP;
    FOREACH preview IN ARRAY ARRAY['non-preview', 'preview'] LOOP
        FOREACH status_label IN ARRAY session_statuses LOOP
            labels := array_append(labels, 'deck_material_sessions ' || preview || ' ' || status_label);
        END LOOP;
    END LOOP;
    labels := array_append(labels, 'excluded_snapshot_nul');
    FOREACH table_label IN ARRAY ARRAY['job_runs', 'job_attempts'] LOOP
        FOREACH code_label IN ARRAY array_append(moves_codes, 'other') LOOP
            labels := array_append(labels, table_label || ' ' || code_label);
        END LOOP;
    END LOOP;
    FOREACH status_label IN ARRAY run_statuses LOOP
        labels := array_append(labels, 'lab_import_runs ' || status_label);
    END LOOP;
    labels := array_append(labels, 'served_moves_v1_results');
    -- Read every estimate before printing anything, so a read failure cannot leave partial NOTICE output.
    FOREACH table_label IN ARRAY ARRAY['sessions', 'assessment_participants', 'job_runs', 'job_attempts',
            'score_runs', 'score_results'] LOOP
        SELECT round(reltuples)::bigint INTO estimate FROM pg_catalog.pg_class
            WHERE oid = to_regclass('public.' || table_label);
        IF estimate IS NULL THEN
            RAISE undefined_table;
        END IF;
        label := 'planner_estimate ' || table_label;
        totals := jsonb_set(totals, ARRAY[label], to_jsonb(estimate));
        labels := array_append(labels, label);
    END LOOP;
    FOREACH label IN ARRAY labels LOOP
        RAISE NOTICE 'retirement-census-read: % %', label, COALESCE((totals ->> label)::bigint, 0);
    END LOOP;
EXCEPTION
    -- Withhold original error diagnostics, which can contain row values. Emit no partial counts on read failure.
    WHEN lock_not_available THEN
        RAISE EXCEPTION USING ERRCODE = '55P03', MESSAGE = 'retirement-census-read: failed: SQLSTATE 55P03 lock_not_available; nothing read';
    WHEN query_canceled THEN
        RAISE EXCEPTION USING ERRCODE = '57014', MESSAGE = 'retirement-census-read: failed: SQLSTATE 57014 query_canceled; nothing read';
    WHEN deadlock_detected THEN
        RAISE EXCEPTION USING ERRCODE = '40P01', MESSAGE = 'retirement-census-read: failed: SQLSTATE 40P01 deadlock_detected; nothing read';
    WHEN OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'retirement-census-read: failed: SQLSTATE ' || SQLSTATE
            || ' other; nothing read';
END $$;
ROLLBACK;
