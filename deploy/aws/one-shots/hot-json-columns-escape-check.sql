-- Hot JSON columns: 20261104_0001_hot_json_columns, before step 3. The order is in hot-json-columns.sql.
-- Reads only. Counts the sessions and reports whose JSON holds a \u0000 or lone surrogate escape.
-- PostgreSQL reads such a document only after hot_json_escape. These rows take the slow escape
-- path in the trigger and the backfill, and a document that the escape misses gives NULL columns.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261104_0001_hot_json_columns']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261104_0001_hot_json_columns before this one-shot';
    END IF;
END $$;
DO $$
DECLARE
    tenant text;
    previous_tenant text := current_setting('app.current_tenant_id', true);
    sessions_escaped bigint := 0;
    reports_escaped bigint := 0;
BEGIN
    -- An isolated data plane has no organizations rows; Alembic binds its tenant (migration_tenant_id).
    FOR tenant IN SELECT id FROM organizations UNION SELECT bound FROM (
            SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '') AS bound) AS b
            WHERE bound IS NOT NULL ORDER BY 1 LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        sessions_escaped := sessions_escaped + (SELECT count(*) FROM public.sessions AS x WHERE x.tenant_id = tenant AND public.hot_json_escape(CAST(x.instrument_snapshot AS text), false) <> CAST(x.instrument_snapshot AS text));
        reports_escaped := reports_escaped + (SELECT count(*) FROM public.reports AS x WHERE x.tenant_id = tenant AND public.hot_json_escape(CAST(x.payload AS text), false) <> CAST(x.payload AS text));
    END LOOP;
    PERFORM set_config('app.current_tenant_id', COALESCE(previous_tenant, ''), true);
    RAISE NOTICE USING MESSAGE = 'hot-json-columns: ' || sessions_escaped || ' sessions and ' || reports_escaped
        || ' reports hold a \u0000 or lone surrogate escape';
END $$;
COMMIT;
