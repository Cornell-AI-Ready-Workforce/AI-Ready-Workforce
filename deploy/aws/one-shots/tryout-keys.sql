-- Tryout keys: 20261209_0003_dispatch_summary -> 20261217_0001_tryout_keys. See tryout-keys.md.
-- Apply before rolling the API. Old images ignore the new nullable column.
-- SQL repeats Alembic for the production one-shot runner; the parity test covers both paths.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261209_0003_dispatch_summary']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261209_0003_dispatch_summary before this one-shot';
    END IF;
END $$;

ALTER TABLE scenario_assignments ADD COLUMN tryout_key VARCHAR(64);
-- A plain build in this transaction: the table holds one row per organization assignment,
-- and the new column is NULL on every row, so the partial index starts empty.
CREATE UNIQUE INDEX uq_active_tryout_key ON scenario_assignments (tenant_id, tryout_key)
    WHERE removed_at IS NULL AND tryout_key IS NOT NULL;

UPDATE alembic_version SET version_num='20261217_0001_tryout_keys' WHERE version_num='20261209_0003_dispatch_summary';
COMMIT;
