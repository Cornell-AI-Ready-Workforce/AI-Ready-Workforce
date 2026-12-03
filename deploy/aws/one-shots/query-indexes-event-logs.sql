-- Query indexes: 20261113_0001_call_metrics -> 20261202_0001_query_indexes, step 1 of 3. The order is in query-indexes.sql.
-- One statement outside a transaction: CREATE INDEX CONCURRENTLY takes SHARE UPDATE EXCLUSIVE, so
-- reads and writes continue while it builds. It waits for open transactions on event_logs to end.
-- If it fails, it leaves an INVALID index; query-indexes.sql refuses it. Retry: run
-- query-indexes-drop-invalid.sql, then this file again.
CREATE INDEX CONCURRENTLY ix_event_logs_session_started ON public.event_logs (tenant_id, session_id, created_at) INCLUDE (producer, actor, trust_class) WHERE event_type = 'session_started';
