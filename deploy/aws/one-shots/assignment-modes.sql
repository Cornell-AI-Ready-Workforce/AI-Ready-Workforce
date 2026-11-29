-- Assignment modes (L599/L600): 20261110_0002_job_idempotency -> 20261110_0003_assignment_modes.
-- Apply before rolling the API and worker. Old images keep working with the pinned default.
-- SQL repeats Alembic for the production one-shot runner; the parity test covers both paths under forced RLS.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261110_0002_job_idempotency']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261110_0002_job_idempotency before this one-shot';
    END IF;
END $$;

ALTER TABLE scenario_assignments ADD COLUMN mode TEXT DEFAULT 'pinned' NOT NULL;
ALTER TABLE scenario_assignments ADD CONSTRAINT ck_scenario_assignment_mode CHECK (mode IN ('pinned','follow_latest'));
CREATE TABLE scenario_copies (
    tenant_id VARCHAR(100) NOT NULL,
    task_family_id VARCHAR(36) NOT NULL,
    assignment_id VARCHAR(36) NOT NULL,
    source_version INTEGER NOT NULL,
    family_version INTEGER NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    created_by VARCHAR(255) NOT NULL,
    PRIMARY KEY (tenant_id, task_family_id),
    CONSTRAINT fk_scenario_copy_assignment FOREIGN KEY (tenant_id, assignment_id)
        REFERENCES scenario_assignments (tenant_id, id)
);
CREATE INDEX ix_scenario_copies_tenant_id ON scenario_copies (tenant_id);
ALTER TABLE "scenario_copies" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "scenario_copies" FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_access ON scenario_copies
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), ''));

DO $$ DECLARE tenant text;
    previous_tenant text := current_setting('app.current_tenant_id', true);
BEGIN
    FOR tenant IN SELECT id FROM organizations UNION SELECT bound FROM (
        SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '') AS bound) b
        WHERE bound IS NOT NULL ORDER BY 1 LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        INSERT INTO scenario_copies
            (tenant_id, task_family_id, assignment_id, source_version, family_version, created_at, created_by)
        SELECT DISTINCT ON (tenant_id, task_family_id)
            tenant_id, task_family_id, id, source_version, source_version, assigned_at, assigned_by
        FROM scenario_assignments WHERE tenant_id = tenant
        ORDER BY tenant_id, task_family_id, assigned_at, id;
    END LOOP;
    PERFORM set_config('app.current_tenant_id', COALESCE(previous_tenant, ''), true);
END $$;

DO $$ DECLARE r text; BEGIN
    FOREACH r IN ARRAY ARRAY['aiw_app','aiw_app_test'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=r) THEN
            EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON scenario_copies TO %I',r);
        END IF;
    END LOOP;
END $$;

UPDATE alembic_version SET version_num='20261110_0003_assignment_modes' WHERE version_num='20261110_0002_job_idempotency';
COMMIT;
