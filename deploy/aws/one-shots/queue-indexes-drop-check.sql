DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_stat_activity
        WHERE datname = current_database() AND pid <> pg_backend_pid()
          AND backend_type = 'client backend' AND state = 'active'
          AND query ~* '(?n)^[[:blank:]]*CREATE INDEX CONCURRENTLY (ix_job_runs_queue_failures|ix_job_runs_queue_completed)[[:space:]]+ON[[:space:]]+public[.]') THEN
        RAISE EXCEPTION 'queue-indexes: a build is active; run queue-indexes-cancel.sql and wait for it to stop';
    END IF;
    IF EXISTS (
        SELECT FROM pg_index
        WHERE indexrelid IN (to_regclass('public.ix_job_runs_queue_failures'),
                             to_regclass('public.ix_job_runs_queue_completed'))
          AND indrelid <> 'public.job_runs'::regclass
    ) THEN
        RAISE EXCEPTION 'queue-indexes: target belongs to a table other than public.job_runs';
    END IF;
END $$
\g
