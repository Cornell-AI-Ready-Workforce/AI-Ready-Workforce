-- Alembic chain: from 20261020_0001_submit_source through revision 20261102_0002 (operator API keys) to 20261102_0001_scenario_revs.
-- Additive: two new tables and one nullable audit column, which the current API and worker images do not read.
-- Run after register and before roll-api-worker.
-- SQL repeats both Alembic migrations for the production one-shot runner; the parity test covers both paths.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261020_0001_submit_source']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261020_0001_submit_source before this one-shot';
    END IF;
END $$;
-- Scenario assignment writes task_families, then appends audit; take the locks in that order.
LOCK TABLE task_families IN SHARE ROW EXCLUSIVE MODE;

-- 20261102_0002_operator_api_keys
CREATE TABLE operator_api_keys (
    id varchar(36) NOT NULL,
    subject varchar(255) NOT NULL,
    label varchar(100) NOT NULL,
    key_hash varchar(64) NOT NULL,
    created_at timestamptz NOT NULL,
    last_used_at timestamptz,
    revoked_at timestamptz,
    revoked_by varchar(255),
    PRIMARY KEY (id),
    CONSTRAINT uq_operator_api_keys_key_hash UNIQUE (key_hash),
    CONSTRAINT ck_operator_api_keys_label CHECK (char_length(btrim(label)) BETWEEN 1 AND 100),
    CONSTRAINT ck_operator_api_keys_key_hash CHECK (key_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_operator_api_keys_revoked CHECK ((revoked_at IS NULL) = (revoked_by IS NULL))
);
ALTER TABLE operator_api_keys ENABLE ROW LEVEL SECURITY;
ALTER TABLE operator_api_keys FORCE ROW LEVEL SECURITY;
CREATE POLICY operator_select ON operator_api_keys FOR SELECT
    USING (current_setting('app.actor_type', true) = 'platform_operator');
CREATE POLICY operator_insert ON operator_api_keys FOR INSERT
    WITH CHECK (current_setting('app.actor_type', true) = 'platform_operator');
CREATE POLICY operator_update ON operator_api_keys FOR UPDATE
    USING (current_setting('app.actor_type', true) = 'platform_operator')
    WITH CHECK (current_setting('app.actor_type', true) = 'platform_operator');
CREATE POLICY key_digest_select ON operator_api_keys FOR SELECT
    USING (key_hash = NULLIF(current_setting('app.operator_api_key_digest', true), ''));
DO $$ DECLARE r text; BEGIN
    FOREACH r IN ARRAY ARRAY['aiw_app', 'aiw_app_test'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('GRANT SELECT, INSERT, UPDATE ON operator_api_keys TO %I', r);
            EXECUTE format('REVOKE DELETE ON operator_api_keys FROM %I', r);
        END IF;
    END LOOP;
END $$;
ALTER TABLE platform_operator_audit_logs ADD COLUMN api_key_id varchar(36);

-- 20261102_0001_scenario_revs
CREATE TABLE scenario_revisions (
    id varchar(36) PRIMARY KEY, tenant_id varchar(100) NOT NULL,
    task_family_id varchar(36) NOT NULL, version integer NOT NULL, digest varchar(64) NOT NULL,
    bundle text NOT NULL, actor_subject varchar(255) NOT NULL, created_at timestamptz NOT NULL,
    reverted_from_version integer, import_idempotency_key varchar(128), import_fingerprint varchar(64),
    CONSTRAINT uq_scenario_revisions_tenant_id_id UNIQUE (tenant_id,id),
    CONSTRAINT uq_scenario_revision_version UNIQUE (tenant_id,task_family_id,version),
    CONSTRAINT fk_scenario_revision_family FOREIGN KEY (tenant_id,task_family_id) REFERENCES task_families(tenant_id,id),
    CONSTRAINT ck_scenario_revision_version CHECK (version >= 1),
    CONSTRAINT ck_scenario_revision_import CHECK ((import_idempotency_key IS NULL) = (import_fingerprint IS NULL)));
CREATE UNIQUE INDEX uq_scenario_revision_import_key ON scenario_revisions (tenant_id, import_idempotency_key)
    WHERE import_idempotency_key IS NOT NULL;
CREATE INDEX ix_scenario_revisions_tenant_id ON scenario_revisions (tenant_id);
ALTER TABLE scenario_revisions ENABLE ROW LEVEL SECURITY;
ALTER TABLE scenario_revisions FORCE ROW LEVEL SECURITY;
CREATE POLICY operator_read ON scenario_revisions FOR SELECT
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')
           AND current_setting('app.actor_type', true) IN ('operator','platform_operator'));
CREATE POLICY operator_append ON scenario_revisions FOR INSERT
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')
                AND current_setting('app.actor_type', true) IN ('operator','platform_operator'));
DO $$ DECLARE r text; BEGIN
    FOREACH r IN ARRAY ARRAY['aiw_app','aiw_app_test'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=r) THEN
            EXECUTE format('GRANT SELECT, INSERT ON scenario_revisions TO %I',r);
            EXECUTE format('REVOKE UPDATE, DELETE ON scenario_revisions FROM %I',r);
        END IF;
    END LOOP;
END $$;

UPDATE alembic_version SET version_num='20261102_0001_scenario_revs' WHERE version_num='20261020_0001_submit_source';
COMMIT;

-- Reverse (run only after the API and worker are back on the old images):
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- SET LOCAL statement_timeout = '60s';
-- DO $$ BEGIN
--     IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261102_0001_scenario_revs']::varchar[] THEN
--         RAISE EXCEPTION 'alembic_version was not 20261102_0001_scenario_revs before this one-shot';
--     END IF;
-- END $$;
-- -- Forced RLS hides every row from the owner; lift it so the emptiness check sees them.
-- ALTER TABLE scenario_revisions NO FORCE ROW LEVEL SECURITY;
-- DO $$ BEGIN
--     IF EXISTS (SELECT 1 FROM scenario_revisions) THEN
--         RAISE EXCEPTION 'Refusing to discard populated scenario revision history';
--     END IF;
-- END $$;
-- DROP TABLE scenario_revisions;
-- -- api_key_id is a hash input: the lock holds audit writes while the check and the drop run.
-- LOCK TABLE platform_operator_audit_logs IN ACCESS EXCLUSIVE MODE;
-- DO $$ BEGIN
--     IF EXISTS (SELECT 1 FROM platform_operator_audit_logs WHERE api_key_id IS NOT NULL) THEN
--         RAISE EXCEPTION 'Refusing to downgrade: platform_operator_audit_logs has rows with api_key_id, which their entry hashes include';
--     END IF;
-- END $$;
-- ALTER TABLE platform_operator_audit_logs DROP COLUMN api_key_id;
-- DROP TABLE operator_api_keys;
-- UPDATE alembic_version SET version_num='20261020_0001_submit_source' WHERE version_num='20261102_0001_scenario_revs';
-- COMMIT;
