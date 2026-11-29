-- LLM gateway: 20261006_0001_org_status -> 20261012_0001_llm_gateway.
-- Nullable columns preserve existing calls. Apply before rolling the API and worker; the old images never read or write the columns.
-- Apply before llm-hedge.sql and llm-linkage.sql.
BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261006_0001_org_status']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261006_0001_org_status before this one-shot';
    END IF;
END $$;

ALTER TABLE public.llm_call_records
    ADD COLUMN gateway_call_id VARCHAR(64),
    ADD COLUMN upstream_response_id VARCHAR(128),
    ADD COLUMN gateway_duration_ms INTEGER,
    ADD COLUMN gateway_overhead_ms INTEGER,
    ADD COLUMN gateway_attempted_retries INTEGER,
    ADD COLUMN gateway_attempted_fallbacks INTEGER,
    ADD COLUMN upstream_model VARCHAR(128);

UPDATE alembic_version SET version_num='20261012_0001_llm_gateway' WHERE version_num='20261006_0001_org_status';

COMMIT;

-- Reverse (run only after the API and worker are back on the old images):
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- SET LOCAL statement_timeout = '60s';
-- DO $$ BEGIN
--     IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261012_0001_llm_gateway']::varchar[] THEN
--         RAISE EXCEPTION 'alembic_version was not 20261012_0001_llm_gateway before this one-shot';
--     END IF;
-- END $$;
-- ALTER TABLE public.llm_call_records
--     DROP COLUMN upstream_model,
--     DROP COLUMN gateway_attempted_fallbacks,
--     DROP COLUMN gateway_attempted_retries,
--     DROP COLUMN gateway_overhead_ms,
--     DROP COLUMN gateway_duration_ms,
--     DROP COLUMN upstream_response_id,
--     DROP COLUMN gateway_call_id;
-- UPDATE alembic_version SET version_num='20261006_0001_org_status' WHERE version_num='20261012_0001_llm_gateway';
-- COMMIT;
