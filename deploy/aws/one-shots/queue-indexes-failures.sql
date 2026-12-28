\set ON_ERROR_STOP on
\ir queue-indexes-preflight.sql
CREATE INDEX CONCURRENTLY ix_job_runs_queue_failures ON public.job_runs
    (tenant_id, status) WHERE status IN ('running', 'failed_permanent');
