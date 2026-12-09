-- Run outside a transaction after its preflight.
CREATE UNIQUE INDEX CONCURRENTLY uq_job_attempts_one_running ON public.job_attempts (tenant_id, job_id) WHERE status = 'running';
