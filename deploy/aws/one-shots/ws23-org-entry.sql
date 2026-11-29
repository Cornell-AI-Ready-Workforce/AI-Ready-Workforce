-- WS23 per-organization study and tryout entry: Alembic
-- 20260930_0003_scenario_refs -> 20260930_0004_org_entry, generated with
-- `alembic upgrade 20260930_0003_scenario_refs:head --sql`. Disposable databases
-- use migrations. Run after ws23-org-portal.sql and before roll-api-worker;
-- any failure rolls back whole.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

-- Running upgrade 20260930_0003_scenario_refs -> 20260930_0004_org_entry

ALTER TABLE organizations ADD COLUMN study_entry_run_id VARCHAR(36);

ALTER TABLE organizations ADD COLUMN open_entry_run_id VARCHAR(36);

ALTER TABLE organizations ADD COLUMN study_completion_redirect_url TEXT;

ALTER TABLE organizations ADD COLUMN study_completion_code TEXT;

UPDATE alembic_version SET version_num='20260930_0004_org_entry' WHERE alembic_version.version_num = '20260930_0003_scenario_refs';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20260930_0004_org_entry']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20260930_0003_scenario_refs before this one-shot';
    END IF;
END $$;

COMMIT;

