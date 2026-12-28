\set ON_ERROR_STOP on
-- The release runner sends each DROP returned by the query as a separate autocommit command.
SET lock_timeout = '5s';
SET statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM public.alembic_version)
            IS DISTINCT FROM ARRAY['20261225_0001_queue_indexes']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261225_0001_queue_indexes before this one-shot';
    END IF;
END $$;
\ir queue-indexes-drop-check.sql

SELECT format('DROP INDEX CONCURRENTLY IF EXISTS public.%I;', c.relname)
FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
WHERE i.indexrelid IN (
    to_regclass('public.ix_job_runs_queue_failures'),
    to_regclass('public.ix_job_runs_queue_completed')
)
ORDER BY c.relname
\gexec

DO $$ BEGIN
    UPDATE public.alembic_version SET version_num = '20261218_0001_result_per_run'
        WHERE version_num = '20261225_0001_queue_indexes';
    IF NOT FOUND THEN
        RAISE EXCEPTION 'queue-indexes: revision changed during reverse';
    END IF;
END $$;
