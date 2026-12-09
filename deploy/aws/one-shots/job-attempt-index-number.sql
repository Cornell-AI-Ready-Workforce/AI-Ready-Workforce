-- Run outside a transaction after its preflight.
CREATE UNIQUE INDEX CONCURRENTLY uq_job_attempts_tenant_job_number ON public.job_attempts (tenant_id, job_id, attempt_no);
