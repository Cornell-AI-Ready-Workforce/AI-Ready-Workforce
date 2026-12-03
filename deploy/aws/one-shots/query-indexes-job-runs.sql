-- Query indexes: 20261113_0001_call_metrics -> 20261202_0001_query_indexes, step 2 of 3. The order is in query-indexes.sql.
-- One statement outside a transaction: CREATE INDEX CONCURRENTLY takes SHARE UPDATE EXCLUSIVE, so
-- reads and writes continue while it builds. It waits for open transactions on job_runs to end.
-- If it fails, it leaves an INVALID index; query-indexes.sql refuses it. Retry: run
-- query-indexes-drop-invalid.sql, then this file again.
CREATE INDEX CONCURRENTLY ix_job_runs_tenant_created ON public.job_runs (tenant_id, created_at);
