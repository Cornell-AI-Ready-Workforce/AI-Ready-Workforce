-- Run order and failed-build recovery: query-indexes.md. Run this statement outside a transaction.
CREATE INDEX CONCURRENTLY ix_job_runs_tenant_created ON public.job_runs (tenant_id, created_at);
