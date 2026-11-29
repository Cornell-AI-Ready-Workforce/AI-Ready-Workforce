-- Hot JSON columns: 20261104_0001_hot_json_columns, step 2 of 5. The order is in hot-json-columns.sql.
-- One statement outside a transaction: CREATE INDEX CONCURRENTLY takes SHARE UPDATE EXCLUSIVE, so
-- reads and writes continue while it builds. It waits for open transactions on sessions to end.
-- If it fails, it leaves an INVALID index; the backfill and not-null steps refuse it. Retry: run
-- hot-json-columns-index-drop.sql, then this file again.
CREATE INDEX CONCURRENTLY ix_sessions_tenant_instrument_case ON public.sessions (tenant_id, instrument_case_id);
