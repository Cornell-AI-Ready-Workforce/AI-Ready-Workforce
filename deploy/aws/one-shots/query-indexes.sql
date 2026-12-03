-- Verify all five concurrent builds before advancing the migration head. See query-indexes.md.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$
DECLARE
    name text;
BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version)
            IS DISTINCT FROM ARRAY['20261113_0001_call_metrics']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261113_0001_call_metrics before this one-shot';
    END IF;
    FOREACH name IN ARRAY ARRAY[
        'ix_event_logs_session_started',
        'ix_job_runs_tenant_created',
        'ix_llm_call_records_tenant_created_at',
        'ix_employee_links_tenant_batch_row',
        'ix_employee_upload_batches_tenant_scenario'
    ] LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_index WHERE indexrelid = to_regclass('public.' || name) AND indisvalid) THEN
            RAISE EXCEPTION 'query-indexes: % is missing or INVALID; run query-indexes-drop-invalid.sql, then its index file', name;
        END IF;
    END LOOP;
END $$;

UPDATE alembic_version SET version_num='20261202_0001_query_indexes'
WHERE version_num='20261113_0001_call_metrics';
COMMIT;

-- Reverse (the indexes change no result, so any image may run):
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- SET LOCAL statement_timeout = '60s';
-- DO $$ BEGIN
--     IF (SELECT array_agg(version_num) FROM alembic_version)
--             IS DISTINCT FROM ARRAY['20261202_0001_query_indexes']::varchar[] THEN
--         RAISE EXCEPTION 'alembic_version was not 20261202_0001_query_indexes before this one-shot';
--     END IF;
-- END $$;
-- DROP INDEX public.ix_employee_upload_batches_tenant_scenario;
-- DROP INDEX public.ix_employee_links_tenant_batch_row;
-- DROP INDEX public.ix_llm_call_records_tenant_created_at;
-- DROP INDEX public.ix_job_runs_tenant_created;
-- DROP INDEX public.ix_event_logs_session_started;
-- UPDATE alembic_version SET version_num='20261113_0001_call_metrics'
-- WHERE version_num='20261202_0001_query_indexes';
-- COMMIT;
