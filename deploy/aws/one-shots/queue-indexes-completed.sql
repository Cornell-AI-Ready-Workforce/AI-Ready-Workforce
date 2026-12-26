CREATE INDEX CONCURRENTLY ix_job_runs_queue_completed ON public.job_runs
    (tenant_id, completed_at, updated_at)
    INCLUDE (job_type, created_at)
    WHERE status = 'completed';
