-- Validate stored statuses and advance the migration head.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version)
            IS DISTINCT FROM ARRAY['20261202_0001_query_indexes']::varchar[] THEN
        RAISE EXCEPTION 'Validate job status checks from the query indexes revision';
    END IF;
END $$;

ALTER TABLE sessions VALIDATE CONSTRAINT ck_sessions_status;
ALTER TABLE job_runs VALIDATE CONSTRAINT ck_job_runs_status;
ALTER TABLE job_attempts VALIDATE CONSTRAINT ck_job_attempts_status;

UPDATE alembic_version SET version_num = '20261209_0001_job_status_checks'
WHERE version_num = '20261202_0001_query_indexes';
COMMIT;
