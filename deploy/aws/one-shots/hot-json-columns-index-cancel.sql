-- Hot JSON columns: 20261104_0001_hot_json_columns, stops a waiting or running step 2 build. The order is in hot-json-columns.sql.
-- One statement: cancels each active backend whose query holds the exact step 2 statement, and
-- fails if none does. A canceled build can leave an INVALID index: run hot-json-columns-index-drop.sql,
-- then hot-json-columns-index.sql.
DO $$
DECLARE
    canceled integer;
BEGIN
    SELECT count(*) FILTER (WHERE pg_cancel_backend(pid)) INTO canceled FROM pg_stat_activity
        WHERE datname = current_database() AND pid <> pg_backend_pid() AND backend_type = 'client backend'
            AND state = 'active'
            AND strpos(query, 'CREATE INDEX CONCURRENTLY ix_sessions_tenant_instrument_case ON public.sessions (tenant_id, instrument_case_id);') > 0 AND strpos(query, 'pg_cancel_backend') = 0;
    IF canceled = 0 THEN
        RAISE EXCEPTION 'hot-json-columns: no build of ix_sessions_tenant_instrument_case was running';
    END IF;
    RAISE NOTICE USING MESSAGE = 'hot-json-columns: canceled ' || canceled || ' build(s) of ix_sessions_tenant_instrument_case';
END $$;
