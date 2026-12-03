-- Remove invalid indexes left by interrupted concurrent builds. See query-indexes.md.
-- An invalid index serves no query. DROP INDEX takes ACCESS EXCLUSIVE on its table for a moment;
-- the 5-second lock timeout stops the drop before it holds up request writes for longer.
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
    FOR name IN SELECT c.relname FROM pg_index AS i JOIN pg_class AS c ON c.oid = i.indexrelid
            WHERE c.oid IN (
                to_regclass('public.ix_event_logs_session_started'),
                to_regclass('public.ix_job_runs_tenant_created'),
                to_regclass('public.ix_llm_call_records_tenant_created_at'),
                to_regclass('public.ix_employee_links_tenant_batch_row'),
                to_regclass('public.ix_employee_upload_batches_tenant_scenario')
            )
            AND NOT i.indisvalid ORDER BY 1 LOOP
        EXECUTE format('DROP INDEX public.%I', name);
        RAISE NOTICE 'query-indexes: dropped INVALID %', name;
    END LOOP;
END $$;
COMMIT;
