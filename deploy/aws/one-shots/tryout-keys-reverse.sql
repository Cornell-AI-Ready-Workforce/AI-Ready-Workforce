-- Reverse tryout-keys.sql: 20261217_0001_tryout_keys -> 20261209_0003_dispatch_summary. See tryout-keys.md.
-- Use only after the previous API is live again. Refuses while an active assignment holds a key.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261217_0001_tryout_keys']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261217_0001_tryout_keys before this one-shot';
    END IF;
END $$;

-- Take the lock DROP COLUMN needs before the count, so no key can be set between the count and the drop.
LOCK TABLE scenario_assignments IN ACCESS EXCLUSIVE MODE;

-- scenario_assignments forces tenant RLS, so count each organization through app.current_tenant_id.
DO $$ DECLARE tenant text;
    keyed bigint := 0;
    previous_tenant text := current_setting('app.current_tenant_id', true);
BEGIN
    FOR tenant IN SELECT id FROM organizations UNION SELECT bound FROM (
        SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '') AS bound) b
        WHERE bound IS NOT NULL ORDER BY 1 LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        keyed := keyed + (SELECT count(*) FROM scenario_assignments
            WHERE tenant_id = tenant AND removed_at IS NULL AND tryout_key IS NOT NULL);
    END LOOP;
    PERFORM set_config('app.current_tenant_id', COALESCE(previous_tenant, ''), true);
    IF keyed > 0 THEN
        RAISE EXCEPTION 'tryout-keys-reverse: % active assignments hold a tryout key; remove each with aiw_ops tryout remove first', keyed;
    END IF;
END $$;

DROP INDEX uq_active_tryout_key;
ALTER TABLE scenario_assignments DROP COLUMN tryout_key;

UPDATE alembic_version SET version_num='20261209_0003_dispatch_summary' WHERE version_num='20261217_0001_tryout_keys';
COMMIT;
