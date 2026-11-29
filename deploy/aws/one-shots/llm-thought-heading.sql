-- LLM thought heading: 20261104_0001_hot_json_columns -> 20261107_0001_thought_heading.
-- A nullable column preserves existing calls. Apply before rolling the API and worker; the old images never read or write the column.
BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261104_0001_hot_json_columns']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261104_0001_hot_json_columns before this one-shot';
    END IF;
END $$;

ALTER TABLE public.llm_call_records
    ADD COLUMN thought_heading VARCHAR(160);

UPDATE alembic_version SET version_num='20261107_0001_thought_heading' WHERE version_num='20261104_0001_hot_json_columns';

COMMIT;

-- Reverse (run only after the API and worker are back on the old images):
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- SET LOCAL statement_timeout = '60s';
-- DO $$ BEGIN
--     IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261107_0001_thought_heading']::varchar[] THEN
--         RAISE EXCEPTION 'alembic_version was not 20261107_0001_thought_heading before this one-shot';
--     END IF;
-- END $$;
-- ALTER TABLE public.llm_call_records
--     DROP COLUMN thought_heading;
-- UPDATE alembic_version SET version_num='20261104_0001_hot_json_columns' WHERE version_num='20261107_0001_thought_heading';
-- COMMIT;
