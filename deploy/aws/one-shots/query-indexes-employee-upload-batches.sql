-- Run order and failed-build recovery: query-indexes.md. Run this statement outside a transaction.
CREATE INDEX CONCURRENTLY ix_employee_upload_batches_tenant_scenario ON public.employee_upload_batches (tenant_id, scenario_id);
