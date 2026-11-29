-- LLM linkage: 20261012_0002_llm_hedge -> 20261012_0001_llm_linkage.
-- Nullable columns preserve existing calls. Apply before rolling the API and worker.
-- Run between batches with the worker scaled to 1, after checking pg_relation_size('llm_call_records').
-- The one-shot runner executes one transaction, so the index cannot use CONCURRENTLY.
BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261012_0002_llm_hedge']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261012_0002_llm_hedge before this one-shot';
    END IF;
END $$;

ALTER TABLE public.llm_call_records
    ADD COLUMN assistant_turn_id VARCHAR(36),
    ADD COLUMN request_message_id VARCHAR(36),
    ADD COLUMN step_index INTEGER,
    ADD COLUMN tool_invocation_id VARCHAR(36);

CREATE INDEX ix_llm_call_records_session_turn ON public.llm_call_records (session_id, assistant_turn_id);

UPDATE alembic_version SET version_num='20261012_0001_llm_linkage' WHERE version_num='20261012_0002_llm_hedge';

COMMIT;

-- Reverse (run only after the API and worker are back on the old images):
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- SET LOCAL statement_timeout = '60s';
-- DO $$ BEGIN
--     IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261012_0001_llm_linkage']::varchar[] THEN
--         RAISE EXCEPTION 'alembic_version was not 20261012_0001_llm_linkage before this one-shot';
--     END IF;
-- END $$;
-- DROP INDEX public.ix_llm_call_records_session_turn;
-- ALTER TABLE public.llm_call_records
--     DROP COLUMN tool_invocation_id,
--     DROP COLUMN step_index,
--     DROP COLUMN request_message_id,
--     DROP COLUMN assistant_turn_id;
-- UPDATE alembic_version SET version_num='20261012_0002_llm_hedge' WHERE version_num='20261012_0001_llm_linkage';
-- COMMIT;
