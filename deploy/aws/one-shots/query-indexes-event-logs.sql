-- Run order and failed-build recovery: query-indexes.md. Run this statement outside a transaction.
CREATE INDEX CONCURRENTLY ix_event_logs_session_started ON public.event_logs (tenant_id, session_id, created_at) INCLUDE (producer, actor, trust_class) WHERE event_type = 'session_started';
