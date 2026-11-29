-- Hot JSON columns: 20261104_0001_hot_json_columns, step 4 of 5, after the roll. The order is in hot-json-columns.sql.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN ('20261104_0001_hot_json_columns', '20261107_0001_thought_heading', '20261110_0001_rubric_writes', '20261110_0002_job_idempotency', '20261110_0003_assignment_modes')) <> 1
            FROM alembic_version) THEN
        RAISE EXCEPTION 'alembic_version was not one of 20261104_0001_hot_json_columns, 20261107_0001_thought_heading, 20261110_0001_rubric_writes, 20261110_0002_job_idempotency, 20261110_0003_assignment_modes before this one-shot';
    END IF;
END $$;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_index WHERE indexrelid = to_regclass('public.ix_sessions_tenant_instrument_case') AND indisvalid) THEN
        RAISE EXCEPTION 'hot-json-columns: ix_sessions_tenant_instrument_case is missing or INVALID; run hot-json-columns-index-drop.sql, then hot-json-columns-index.sql';
    END IF;
END $$;
DO $$
DECLARE
    tenant text;
    previous_tenant text := current_setting('app.current_tenant_id', true);
    sessions_pending bigint := 0;
    sessions_refused bigint := 0;
    sessions_unreadable bigint := 0;
    reports_pending bigint := 0;
    reports_refused bigint := 0;
    reports_unreadable bigint := 0;
    session_ids text[] := '{}';
    report_ids text[] := '{}';
BEGIN
    -- An isolated data plane has no organizations rows; Alembic binds its tenant (migration_tenant_id).
    FOR tenant IN SELECT id FROM organizations UNION SELECT bound FROM (
            SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '') AS bound) AS b
            WHERE bound IS NOT NULL ORDER BY 1 LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        SELECT sessions_pending + count(*) FILTER (WHERE case_id IS NOT NULL AND differs),
               sessions_refused + count(*) FILTER (WHERE case_id IS NULL AND NOT unreadable),
               sessions_unreadable + count(*) FILTER (WHERE unreadable),
               session_ids || COALESCE((array_agg(id ORDER BY id) FILTER (WHERE case_id IS NULL))[1:20], '{}')
            INTO sessions_pending, sessions_refused, sessions_unreadable, session_ids FROM (
            SELECT CAST(s.id AS text) AS id, d.case_id, d.title, d.assessment_format, d.unreadable,
                (s.instrument_case_id, s.instrument_case_title, s.instrument_assessment_format)
                    IS DISTINCT FROM (d.case_id, d.title, d.assessment_format) AS differs
            FROM sessions AS s CROSS JOIN LATERAL public.hot_json_session_columns(s.instrument_snapshot, s.tenant_id) AS d
            WHERE s.tenant_id = tenant
        ) AS derived;
        SELECT reports_pending + count(*) FILTER (WHERE score_result_id IS NOT NULL AND differs),
               reports_refused + count(*) FILTER (WHERE score_result_id IS NULL AND NOT unreadable),
               reports_unreadable + count(*) FILTER (WHERE unreadable),
               report_ids || COALESCE((array_agg(session_id ORDER BY session_id) FILTER (WHERE score_result_id IS NULL))[1:20], '{}')
            INTO reports_pending, reports_refused, reports_unreadable, report_ids FROM (
            SELECT CAST(r.session_id AS text) AS session_id, d.score_result_id, d.unreadable,
                r.score_result_id IS DISTINCT FROM d.score_result_id AS differs
            FROM reports AS r CROSS JOIN LATERAL public.hot_json_report_columns(r.payload) AS d
            WHERE r.tenant_id = tenant
        ) AS derived;
    END LOOP;
    PERFORM set_config('app.current_tenant_id', COALESCE(previous_tenant, ''), true);
    IF sessions_pending + reports_pending > 0 THEN
        RAISE EXCEPTION USING MESSAGE = 'hot-json-columns: ' || sessions_pending || ' sessions and ' || reports_pending
            || ' reports still differ from their JSON; run hot-json-columns-backfill.sql again';
    END IF;
    IF sessions_refused + reports_refused + sessions_unreadable + reports_unreadable > 0 THEN
        RAISE EXCEPTION USING MESSAGE = 'hot-json-columns: the runtime refuses ' || sessions_refused || ' sessions and '
            || reports_refused || ' reports, and ' || sessions_unreadable || ' sessions and ' || reports_unreadable
            || ' reports cannot be read as JSON; repair these rows. Sessions: '
            || COALESCE(NULLIF(array_to_string(session_ids[1:20], ', '), ''), 'none') || '. Reports, by session ID: '
            || COALESCE(NULLIF(array_to_string(report_ids[1:20], ', '), ''), 'none') || '.';
    END IF;
END $$;
DO $$
DECLARE
    tenant text;
    previous_tenant text := current_setting('app.current_tenant_id', true);
    mismatched text[] := '{}';
BEGIN
    -- An isolated data plane has no organizations rows; Alembic binds its tenant (migration_tenant_id).
    FOR tenant IN SELECT id FROM organizations UNION SELECT bound FROM (
            SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '') AS bound) AS b
            WHERE bound IS NOT NULL ORDER BY 1 LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        mismatched := mismatched || ARRAY(SELECT CAST(session_id AS text) FROM (
            SELECT r.session_id FROM reports AS r
            CROSS JOIN LATERAL (SELECT CAST(public.hot_json_escape(CAST(r.payload AS text), false) AS json) -> 'score_result' AS embedded OFFSET 0) AS p
            LEFT JOIN score_results AS s ON s.tenant_id = r.tenant_id AND s.id = r.score_result_id
            CROSS JOIN LATERAL (SELECT CAST(public.hot_json_escape(CAST(s.trigger_codes AS text), false) AS json) AS trigger_codes,
                CAST(public.hot_json_escape(CAST(s.dimension_scores AS text), false) AS json) AS dimension_scores OFFSET 0) AS t
            WHERE r.tenant_id = tenant AND r.score_result_id IS NOT NULL AND NOT COALESCE(
                s.session_id = r.session_id AND p.embedded ->> 'id' = s.id
                AND CASE WHEN json_typeof(p.embedded -> 'overall_score') = 'null' THEN s.overall_score IS NULL
                    WHEN json_typeof(p.embedded -> 'overall_score') = 'number'
                        AND pg_input_is_valid(p.embedded ->> 'overall_score', 'double precision')
                        THEN CAST(p.embedded ->> 'overall_score' AS double precision) = s.overall_score
                    ELSE false END
                AND CASE WHEN json_typeof(p.embedded -> 'scored_at') = 'string'
                        AND pg_input_is_valid(p.embedded ->> 'scored_at', 'timestamptz')
                        THEN CAST(p.embedded ->> 'scored_at' AS timestamptz) = s.scored_at
                    ELSE false END
                AND CASE WHEN json_typeof(p.embedded -> 'needs_human_review') = 'boolean'
                        THEN CAST(p.embedded ->> 'needs_human_review' AS boolean) = s.needs_human_review
                    ELSE false END
                AND CAST(p.embedded -> 'trigger_codes' AS jsonb) = CAST(t.trigger_codes AS jsonb)
                AND CAST(p.embedded -> 'dimension_scores' AS jsonb) = CAST(t.dimension_scores AS jsonb)
                -- Legacy ScoreResult serialization omits its default protocol.
                AND CASE WHEN p.embedded -> 'scoring_protocol' IS NULL THEN 'legacy'
                    WHEN json_typeof(p.embedded -> 'scoring_protocol') = 'string'
                        THEN p.embedded ->> 'scoring_protocol' END = s.scoring_protocol, false)
        ) AS m ORDER BY 1);
    END LOOP;
    PERFORM set_config('app.current_tenant_id', COALESCE(previous_tenant, ''), true);
    IF cardinality(mismatched) > 0 THEN
        RAISE EXCEPTION USING MESSAGE = 'hot-json-columns: ' || cardinality(mismatched)
            || ' reports differ from their score result; repair these rows. Reports, by session ID: '
            || array_to_string(mismatched[1:20], ', ') || '.';
    END IF;
END $$;
ALTER TABLE public.sessions ADD CONSTRAINT sessions_instrument_case_id_not_null NOT NULL instrument_case_id NOT VALID;
ALTER TABLE public.sessions ADD CONSTRAINT sessions_instrument_case_title_not_null NOT NULL instrument_case_title NOT VALID;
ALTER TABLE public.sessions ADD CONSTRAINT sessions_instrument_assessment_format_not_null NOT NULL instrument_assessment_format NOT VALID;
ALTER TABLE public.reports ADD CONSTRAINT reports_score_result_id_not_null NOT NULL score_result_id NOT VALID;

COMMIT;

-- Reverse, before rolling back to the previous image:
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- ALTER TABLE public.sessions DROP CONSTRAINT sessions_instrument_case_id_not_null;
-- ALTER TABLE public.sessions DROP CONSTRAINT sessions_instrument_case_title_not_null;
-- ALTER TABLE public.sessions DROP CONSTRAINT sessions_instrument_assessment_format_not_null;
-- ALTER TABLE public.reports DROP CONSTRAINT reports_score_result_id_not_null;
-- COMMIT;
