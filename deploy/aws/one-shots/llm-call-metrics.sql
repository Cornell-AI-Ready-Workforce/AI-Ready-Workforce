-- Call observations: 20261115_0001_score_promotions -> 20261113_0001_call_metrics.
-- Apply before rolling API and worker. Existing rows retain NULL for the four numeric observations and stage.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version)
            IS DISTINCT FROM ARRAY['20261115_0001_score_promotions']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261115_0001_score_promotions before this one-shot';
    END IF;
END $$;

ALTER TABLE public.llm_call_records
    ADD COLUMN first_chunk_ms INTEGER,
    ADD COLUMN first_output_ms INTEGER,
    ADD COLUMN cached_tokens INTEGER,
    ADD COLUMN reasoning_tokens INTEGER,
    ADD COLUMN stage VARCHAR(32);

UPDATE alembic_version SET version_num='20261113_0001_call_metrics'
WHERE version_num='20261115_0001_score_promotions';
COMMIT;

-- Reverse (run only after the API and worker are back on the old images):
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- SET LOCAL statement_timeout = '60s';
-- DO $$ BEGIN
--     IF (SELECT array_agg(version_num) FROM alembic_version)
--             IS DISTINCT FROM ARRAY['20261113_0001_call_metrics']::varchar[] THEN
--         RAISE EXCEPTION 'alembic_version was not 20261113_0001_call_metrics before this one-shot';
--     END IF;
-- END $$;
-- ALTER TABLE public.llm_call_records
--     DROP COLUMN stage,
--     DROP COLUMN reasoning_tokens,
--     DROP COLUMN cached_tokens,
--     DROP COLUMN first_output_ms,
--     DROP COLUMN first_chunk_ms;
-- UPDATE alembic_version SET version_num='20261115_0001_score_promotions'
-- WHERE version_num='20261113_0001_call_metrics';
-- COMMIT;
