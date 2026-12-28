\set ON_ERROR_STOP on
-- The release runner sends each DROP returned by the query as a separate autocommit command.
SET lock_timeout = '5s';
SET statement_timeout = '60s';

\ir queue-indexes-preflight.sql
\ir queue-indexes-drop-check.sql

SELECT format('DROP INDEX CONCURRENTLY IF EXISTS public.%I;', c.relname)
FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
WHERE i.indexrelid IN (
    to_regclass('public.ix_job_runs_queue_failures'),
    to_regclass('public.ix_job_runs_queue_completed')
)
AND NOT i.indisvalid
ORDER BY c.relname
\gexec
