-- Hot JSON columns: 20261104_0001_hot_json_columns, step 3 of 5. The order is in hot-json-columns.sql.
-- The first transaction fixes one batch and commits it. The second fails while rows still differ, so
-- repeat this file until it exits 0.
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
    remaining integer := NULLIF(CAST(COALESCE(NULLIF(current_setting('aiw.hot_json_batch', true), ''), '500') AS integer), 0);
    filled integer;
BEGIN
    -- An isolated data plane has no organizations rows; Alembic binds its tenant (migration_tenant_id).
    FOR tenant IN SELECT id FROM organizations UNION SELECT bound FROM (
            SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '') AS bound) AS b
            WHERE bound IS NOT NULL ORDER BY 1 LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        EXIT WHEN remaining = 0;
        WITH derived AS (
            SELECT CAST(s.id AS text) AS id, d.case_id, d.title, d.assessment_format, d.unreadable,
                (s.instrument_case_id, s.instrument_case_title, s.instrument_assessment_format)
                    IS DISTINCT FROM (d.case_id, d.title, d.assessment_format) AS differs
            FROM sessions AS s CROSS JOIN LATERAL public.hot_json_session_columns(s.instrument_snapshot, s.tenant_id) AS d
            WHERE s.tenant_id = tenant
        ), batch AS (
            SELECT * FROM derived WHERE case_id IS NOT NULL AND differs LIMIT remaining
        )
        UPDATE sessions AS s SET instrument_case_id = batch.case_id, instrument_case_title = batch.title,
            instrument_assessment_format = batch.assessment_format
        FROM batch
        WHERE s.tenant_id = tenant AND s.id = batch.id;
        GET DIAGNOSTICS filled = ROW_COUNT;
        remaining := remaining - filled;
        EXIT WHEN remaining = 0;
        WITH derived AS (
            SELECT CAST(r.session_id AS text) AS session_id, d.score_result_id, d.unreadable,
                r.score_result_id IS DISTINCT FROM d.score_result_id AS differs
            FROM reports AS r CROSS JOIN LATERAL public.hot_json_report_columns(r.payload) AS d
            WHERE r.tenant_id = tenant
        ), batch AS (
            SELECT * FROM derived WHERE score_result_id IS NOT NULL AND differs LIMIT remaining
        )
        UPDATE reports AS r SET score_result_id = batch.score_result_id
        FROM batch
        WHERE r.tenant_id = tenant AND r.session_id = batch.session_id;
        GET DIAGNOSTICS filled = ROW_COUNT;
        remaining := remaining - filled;
    END LOOP;
    PERFORM set_config('app.current_tenant_id', COALESCE(previous_tenant, ''), true);
END $$;

COMMIT;

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN ('20261104_0001_hot_json_columns', '20261107_0001_thought_heading', '20261110_0001_rubric_writes', '20261110_0002_job_idempotency', '20261110_0003_assignment_modes')) <> 1
            FROM alembic_version) THEN
        RAISE EXCEPTION 'alembic_version was not one of 20261104_0001_hot_json_columns, 20261107_0001_thought_heading, 20261110_0001_rubric_writes, 20261110_0002_job_idempotency, 20261110_0003_assignment_modes before this one-shot';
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

COMMIT;
