-- Hot JSON columns: 20261102_0001_revision_format -> 20261104_0001_hot_json_columns, step 1 of 5.
-- deploy/aws/one-shots/README.md gives the rollout order:
-- 1. hot-json-columns.sql, before the roll: adds the nullable columns and the sync triggers. Metadata
--    only, under brief ACCESS EXCLUSIVE locks. From here on, every write from either image takes its
--    columns from its JSON.
-- 2. hot-json-columns-index.sql: builds the case index concurrently, outside a transaction. To stop
--    a waiting build, run hot-json-columns-index-cancel.sql. If the build fails, run
--    hot-json-columns-index-drop.sql, then run it again.
-- 3. hot-json-columns-backfill.sql, before the roll: fixes at most 500 rows per run whose columns
--    differ from their JSON, under row locks. Repeat it until it exits 0. Run it once more after the roll.
--    hot-json-columns-escape-check.sql, before the first run, counts the rows that need the escape.
-- 4. hot-json-columns-not-null.sql, after the roll: refuses while any row differs or the runtime refuses
--    it, then adds NOT VALID NOT NULL constraints. Metadata only.
-- 5. hot-json-columns-validate.sql: validates the constraints under SHARE UPDATE EXCLUSIVE, then drops
--    the sync triggers under brief ACCESS EXCLUSIVE locks.
-- SQL repeats the Alembic migration for the production one-shot runner; the parity tests cover both paths.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261102_0001_revision_format']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261102_0001_revision_format before this one-shot';
    END IF;
END $$;

ALTER TABLE public.sessions ADD COLUMN instrument_case_id varchar(36),
    ADD COLUMN instrument_case_title varchar(255), ADD COLUMN instrument_assessment_format varchar(64);
ALTER TABLE public.reports ADD COLUMN score_result_id varchar(36);

CREATE OR REPLACE FUNCTION public.hot_json_escape(raw text, alternate boolean) RETURNS text
LANGUAGE sql IMMUTABLE AS $fn$
SELECT CASE WHEN strpos(raw, '\u') > 0 AND raw ~ '\\u(0000|[dD][89a-fA-F])' THEN regexp_replace(raw,
    '(?<!\\)((?:\\\\)*)(\\u0000|\\u[dD][89abAB][0-9a-fA-F]{2}(?!\\u[dD][c-fC-F][0-9a-fA-F]{2})|(?<!(?:^|[^\\])(?:\\\\)*\\u[dD][89abAB][0-9a-fA-F]{2})\\u[dD][c-fC-F][0-9a-fA-F]{2})', CASE WHEN alternate THEN '\1\\\\\\\2' ELSE '\1\\\2' END, 'g')
    ELSE raw END
$fn$;

-- The SQL form of validated_snapshot_case (app/schemas/instrument_integrity.py) for the fields
-- these columns hold: the snapshot envelope, the case id as Pydantic parses a UUID, a string title
-- of at most 255 characters, a string scenario, the assessment format or its default, and the case
-- tenant under both names. Other CaseSpec fields are checked at write time only. Each OFFSET 0
-- keeps the planner from pulling up a subquery, so each spelling of the escape and each parse
-- run once per call.
CREATE OR REPLACE FUNCTION public.hot_json_session_case(snapshot json, tenant text,
    OUT case_id text, OUT title text, OUT assessment_format text) LANGUAGE sql STABLE AS $fn$
SELECT CASE WHEN v.valid THEN CAST(CAST(regexp_replace(a.c ->> 'id', '^urn\x3auuid\x3a|[{}]', '', 'g') AS uuid) AS text) END,
    CASE WHEN v.valid THEN a.c ->> 'title' END,
    CASE WHEN v.valid THEN COALESCE(a.c ->> 'assessment_format', 'analysis_simulation') END
FROM (SELECT q.raw, q.escaped <> q.raw AS changed, CAST(q.escaped AS json) AS doc FROM (SELECT CAST(snapshot AS text) AS raw,
    public.hot_json_escape(CAST(snapshot AS text), false) AS escaped OFFSET 0) AS q OFFSET 0) AS e
CROSS JOIN LATERAL (SELECT CASE WHEN json_typeof(e.doc) = 'object' THEN e.doc -> 'case' END AS c OFFSET 0) AS a
CROSS JOIN LATERAL (SELECT CASE WHEN e.changed THEN CAST(public.hot_json_escape(e.raw, true) AS json) -> 'case' END AS c OFFSET 0) AS b
CROSS JOIN LATERAL (SELECT COALESCE(
    CAST(e.doc AS jsonb) ?& ARRAY['snapshot_version', 'task_family', 'variant', 'task_prompt', 'pack', 'rubric', 'flow_config', 'attempt', 'simulation_spec', 'session_scoring_policy']
    AND json_typeof(a.c) = 'object'
    AND json_typeof(a.c -> 'id') = 'string'
    AND (a.c ->> 'id') ~ '^([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|\{[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\}|urn\x3auuid\x3a[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|[0-9a-fA-F]{32})$'
    AND json_typeof(a.c -> 'title') = 'string' AND char_length(a.c ->> 'title') <= 255
    AND json_typeof(a.c -> 'scenario') = 'string'
    AND (a.c -> 'assessment_format' IS NULL OR (json_typeof(a.c -> 'assessment_format') = 'string'
        AND a.c ->> 'assessment_format' IN ('analysis_simulation', 'case_study', 'sql_proficiency', 'facilitator_feedback')))
    AND json_typeof(a.c -> 'tenant_id') = 'string' AND a.c ->> 'tenant_id' = tenant
    AND (a.c -> 'organization_id' IS NULL OR (json_typeof(a.c -> 'organization_id') = 'string'
        AND a.c ->> 'organization_id' = tenant))
    AND (NOT e.changed OR (b.c ->> 'id', b.c ->> 'title', b.c ->> 'assessment_format', b.c ->> 'tenant_id', b.c ->> 'organization_id')
        IS NOT DISTINCT FROM (a.c ->> 'id', a.c ->> 'title', a.c ->> 'assessment_format', a.c ->> 'tenant_id', a.c ->> 'organization_id')),
    false) AS valid OFFSET 0) AS v
$fn$;

-- The SQL form of the ReportModel write listener (app/models/score_reports.py): a non-empty
-- string score_result.id that fits the column.
CREATE OR REPLACE FUNCTION public.hot_json_report_result_id(payload json) RETURNS text LANGUAGE sql STABLE AS $fn$
SELECT CASE WHEN json_typeof(a.id) = 'string' AND char_length(a.id #>> '{}') BETWEEN 1 AND 36
    AND (NOT e.changed OR CAST(public.hot_json_escape(e.raw, true) AS json) #>> '{score_result,id}' IS NOT DISTINCT FROM a.id #>> '{}')
    THEN a.id #>> '{}' END
FROM (SELECT q.raw, q.escaped <> q.raw AS changed, CAST(q.escaped AS json) AS doc FROM (SELECT CAST(payload AS text) AS raw,
    public.hot_json_escape(CAST(payload AS text), false) AS escaped OFFSET 0) AS q OFFSET 0) AS e
CROSS JOIN LATERAL (SELECT e.doc -> 'score_result' -> 'id' AS id OFFSET 0) AS a
$fn$;

-- A document that the SQL cannot read gives NULL columns; its error, which quotes the document, stays here.
CREATE OR REPLACE FUNCTION public.hot_json_session_columns(snapshot json, tenant text, OUT case_id text,
    OUT title text, OUT assessment_format text, OUT unreadable boolean) LANGUAGE plpgsql STABLE AS $fn$
BEGIN
    SELECT d.case_id, d.title, d.assessment_format INTO case_id, title, assessment_format
        FROM public.hot_json_session_case(snapshot, tenant) AS d;
    unreadable := false;
EXCEPTION WHEN untranslatable_character OR invalid_text_representation THEN
    unreadable := true;
END $fn$;

CREATE OR REPLACE FUNCTION public.hot_json_report_columns(payload json, OUT score_result_id text,
    OUT unreadable boolean) LANGUAGE plpgsql STABLE AS $fn$
BEGIN
    score_result_id := public.hot_json_report_result_id(payload);
    unreadable := false;
EXCEPTION WHEN untranslatable_character OR invalid_text_representation THEN
    unreadable := true;
END $fn$;

-- Until the validate step, every write from either image takes its columns from its JSON.
CREATE OR REPLACE FUNCTION public.hot_json_sessions_sync() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    SELECT d.case_id, d.title, d.assessment_format
        INTO NEW.instrument_case_id, NEW.instrument_case_title, NEW.instrument_assessment_format
        FROM public.hot_json_session_columns(NEW.instrument_snapshot, NEW.tenant_id) AS d;
    RETURN NEW;
END $fn$;

CREATE OR REPLACE FUNCTION public.hot_json_reports_sync() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    NEW.score_result_id := (SELECT d.score_result_id FROM public.hot_json_report_columns(NEW.payload) AS d);
    RETURN NEW;
END $fn$;

CREATE OR REPLACE TRIGGER hot_json_sessions_sync BEFORE INSERT OR UPDATE OF instrument_snapshot, tenant_id,
    instrument_case_id, instrument_case_title, instrument_assessment_format ON public.sessions
    FOR EACH ROW EXECUTE FUNCTION public.hot_json_sessions_sync();
CREATE OR REPLACE TRIGGER hot_json_reports_sync BEFORE INSERT OR UPDATE OF payload, score_result_id ON public.reports
    FOR EACH ROW EXECUTE FUNCTION public.hot_json_reports_sync();

UPDATE alembic_version SET version_num='20261104_0001_hot_json_columns' WHERE version_num='20261102_0001_revision_format';
COMMIT;

-- Reverse (run only after the API and worker are back on the old images):
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- SET LOCAL statement_timeout = '60s';
-- DO $$ BEGIN
--     IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261104_0001_hot_json_columns']::varchar[] THEN
--         RAISE EXCEPTION 'alembic_version was not 20261104_0001_hot_json_columns before this one-shot';
--     END IF;
-- END $$;
-- DROP TRIGGER IF EXISTS hot_json_sessions_sync ON public.sessions;
-- DROP TRIGGER IF EXISTS hot_json_reports_sync ON public.reports;
-- DROP FUNCTION IF EXISTS public.hot_json_sessions_sync(), public.hot_json_reports_sync(),
--     public.hot_json_session_columns(json, text), public.hot_json_report_columns(json),
--     public.hot_json_session_case(json, text), public.hot_json_report_result_id(json), public.hot_json_escape(text, boolean);
-- DROP INDEX IF EXISTS public.ix_sessions_tenant_instrument_case;
-- ALTER TABLE public.reports DROP COLUMN score_result_id;
-- ALTER TABLE public.sessions DROP COLUMN instrument_assessment_format, DROP COLUMN instrument_case_title,
--     DROP COLUMN instrument_case_id;
-- UPDATE alembic_version SET version_num='20261102_0001_revision_format' WHERE version_num='20261104_0001_hot_json_columns';
-- COMMIT;
