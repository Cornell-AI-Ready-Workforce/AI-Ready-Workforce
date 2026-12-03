-- Run order and failed-build recovery: query-indexes.md. Run this statement outside a transaction.
CREATE INDEX CONCURRENTLY ix_llm_call_records_tenant_created_at ON public.llm_call_records (tenant_id, created_at);
