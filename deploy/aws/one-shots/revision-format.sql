-- Workspace formats: 20261102_0001_scenario_revs -> 20261102_0001_revision_format, step 1 of 3.
-- Order, one transaction per file:
-- 1. revision-format.sql: adds the nullable column and a NOT VALID CHECK. Metadata only; the brief
--    ACCESS EXCLUSIVE lock scans no rows. Run between batches with the worker scaled to 1, before the roll.
-- 2. revision-format-backfill.sql: fills at most 5,000 missing formats per run, tenant by tenant, under
--    row locks only, so reads and writes continue. Repeat it until step 3 succeeds. An older image writes
--    NULL formats until the roll ends, so run it again after the roll.
-- 3. revision-format-validate.sql, after the roll: refuses while any row still derives a format, then
--    validates the CHECK under SHARE UPDATE EXCLUSIVE (reads and writes continue).
-- A body whose content mode names no format keeps a NULL format; the API returns format_unknown for it.
-- SQL repeats the Alembic migration for the production one-shot runner; the parity test covers both paths.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261102_0001_scenario_revs']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261102_0001_scenario_revs before this one-shot';
    END IF;
END $$;

ALTER TABLE public.candidate_workspace_artifact_revisions ADD COLUMN format varchar(32);
ALTER TABLE public.candidate_workspace_artifact_revisions ADD CONSTRAINT ck_candidate_workspace_revision_format
    CHECK (format IN ('text', 'csv', 'json', 'workbook', 'html_text', 'binary', 'document_v1', 'deck_html_v1', 'output_html_v1', 'source_html_v1', 'purged_unknown')) NOT VALID;

UPDATE alembic_version SET version_num='20261102_0001_revision_format' WHERE version_num='20261102_0001_scenario_revs';
COMMIT;

-- Reverse (run only after the API and worker are back on the old images):
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- SET LOCAL statement_timeout = '60s';
-- DO $$ BEGIN
--     IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261102_0001_revision_format']::varchar[] THEN
--         RAISE EXCEPTION 'alembic_version was not 20261102_0001_revision_format before this one-shot';
--     END IF;
-- END $$;
-- ALTER TABLE public.candidate_workspace_artifact_revisions DROP CONSTRAINT ck_candidate_workspace_revision_format;
-- ALTER TABLE public.candidate_workspace_artifact_revisions DROP COLUMN format;
-- UPDATE alembic_version SET version_num='20261102_0001_scenario_revs' WHERE version_num='20261102_0001_revision_format';
-- COMMIT;
