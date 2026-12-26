BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$
DECLARE
    name text;
BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version)
            IS DISTINCT FROM ARRAY['20261218_0001_result_per_run']::varchar[] THEN
        RAISE EXCEPTION 'queue-indexes requires 20261218_0001_result_per_run';
    END IF;
    FOREACH name IN ARRAY ARRAY['ix_job_runs_queue_failures', 'ix_job_runs_queue_completed'] LOOP
        IF NOT EXISTS (
            SELECT 1 FROM pg_index WHERE indexrelid = to_regclass('public.' || name)
            AND indrelid = 'public.job_runs'::regclass AND indisvalid
        ) THEN
            RAISE EXCEPTION 'queue-indexes: % is missing or INVALID', name;
        END IF;
    END LOOP;
END $$;

UPDATE alembic_version SET version_num = '20261225_0001_queue_indexes'
WHERE version_num = '20261218_0001_result_per_run';
COMMIT;
