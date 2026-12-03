-- Query indexes: the retry for step 1 or 2. The order is in query-indexes.sql.
-- Drops each of the two indexes that a failed or canceled build left INVALID; a valid index stays.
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
            WHERE c.oid IN (to_regclass('public.ix_event_logs_session_started'), to_regclass('public.ix_job_runs_tenant_created'))
            AND NOT i.indisvalid ORDER BY 1 LOOP
        EXECUTE format('DROP INDEX public.%I', name);
        RAISE NOTICE 'query-indexes: dropped INVALID %', name;
    END LOOP;
END $$;
COMMIT;
