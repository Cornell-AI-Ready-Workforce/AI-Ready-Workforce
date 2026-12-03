-- Run order and failed-build recovery: query-indexes.md. Run this statement outside a transaction.
CREATE INDEX CONCURRENTLY ix_employee_links_tenant_batch_row ON public.employee_links (tenant_id, batch_id, row_number);
