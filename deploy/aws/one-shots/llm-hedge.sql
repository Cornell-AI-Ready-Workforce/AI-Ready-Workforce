-- LLM hedge: 20261012_0001_llm_gateway -> 20261012_0002_llm_hedge.
-- Nullable columns preserve existing calls. Apply before rolling the API and worker; the old images never read or write the columns.
-- Apply after llm-gateway.sql and before llm-linkage.sql.
BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261012_0001_llm_gateway']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261012_0001_llm_gateway before this one-shot';
    END IF;
END $$;

ALTER TABLE public.llm_call_records
    ADD COLUMN hedge_role VARCHAR(16),
    ADD COLUMN winner BOOLEAN;

UPDATE alembic_version SET version_num='20261012_0002_llm_hedge' WHERE version_num='20261012_0001_llm_gateway';

COMMIT;

-- Reverse (run only after the API and worker are back on the old images):
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- SET LOCAL statement_timeout = '60s';
-- DO $$ BEGIN
--     IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261012_0002_llm_hedge']::varchar[] THEN
--         RAISE EXCEPTION 'alembic_version was not 20261012_0002_llm_hedge before this one-shot';
--     END IF;
-- END $$;
-- ALTER TABLE public.llm_call_records
--     DROP COLUMN winner,
--     DROP COLUMN hedge_role;
-- UPDATE alembic_version SET version_num='20261012_0001_llm_gateway' WHERE version_num='20261012_0002_llm_hedge';
-- COMMIT;
