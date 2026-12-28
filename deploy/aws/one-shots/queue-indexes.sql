\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
LOCK TABLE public.alembic_version IN SHARE ROW EXCLUSIVE MODE;
\ir queue-indexes-preflight.sql

-- Let this server normalize casts and partial predicates on an empty copy.
CREATE TEMP TABLE queue_reference (LIKE public.job_runs) ON COMMIT DROP;
CREATE INDEX expected_failures ON queue_reference (tenant_id, status)
    WHERE status IN ('running', 'failed_permanent');
CREATE INDEX expected_completed ON queue_reference (tenant_id, completed_at, updated_at)
    INCLUDE (job_type, created_at) WHERE status = 'completed';

DO $$
DECLARE
    suffix text;
    actual regclass;
    expected regclass;
BEGIN
    FOREACH suffix IN ARRAY ARRAY['failures', 'completed'] LOOP
        actual := to_regclass('public.ix_job_runs_queue_' || suffix);
        expected := ('pg_temp.expected_' || suffix)::regclass;
        IF NOT EXISTS (
            SELECT 1 FROM pg_index WHERE indexrelid = actual
            AND indrelid = 'public.job_runs'::regclass AND indisvalid
        ) THEN
            RAISE EXCEPTION 'queue-indexes: ix_job_runs_queue_% is missing or INVALID', suffix;
        END IF;
        -- Only the index and table names differ. Compare the entire access method and body.
        IF (SELECT indisunique FROM pg_index WHERE indexrelid = actual)
           OR substring(pg_get_indexdef(actual) FROM ' USING .*')
              IS DISTINCT FROM substring(pg_get_indexdef(expected) FROM ' USING .*') THEN
            RAISE EXCEPTION 'queue-indexes: wrong definition for ix_job_runs_queue_%', suffix;
        END IF;
    END LOOP;
END $$;

UPDATE public.alembic_version SET version_num = '20261225_0001_queue_indexes'
WHERE version_num = '20261218_0001_result_per_run';
COMMIT;
