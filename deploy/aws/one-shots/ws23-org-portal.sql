-- WS23 org portals, scenario library and employee links: Alembic
-- 20260811_0001 -> 20260930_0003_scenario_refs, generated with
-- `alembic upgrade 20260811_0001:head --sql`. Disposable databases use the
-- migrations. Run once before roll-api-worker; any failure rolls back whole.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

-- Running upgrade 20260811_0001 -> 20260930_0001_ws23_org_portal

ALTER TABLE organizations ADD COLUMN allowed_email_domain VARCHAR(253);

ALTER TABLE organizations ADD COLUMN staff_auth_mode VARCHAR(16) DEFAULT 'sso' NOT NULL;

ALTER TABLE organizations ADD CONSTRAINT ck_organizations_staff_auth_mode CHECK (staff_auth_mode IN ('sso','password'));

ALTER TABLE organizations ADD CONSTRAINT ck_organizations_password_domain CHECK (staff_auth_mode != 'password' OR allowed_email_domain IS NOT NULL);

ALTER TABLE tenant_configs ADD COLUMN portal_features TEXT[] DEFAULT '{dashboard,team,demo,cases,generator,assessments,cohorts,candidates,reports,review_queue,calibration,submissions,governance,ops}'::text[] NOT NULL;

ALTER TABLE tenant_configs ALTER COLUMN portal_features SET DEFAULT '{dashboard,team}'::text[];

ALTER TABLE tenant_configs ADD CONSTRAINT ck_tenant_configs_portal_features CHECK (portal_features <@ '{dashboard,team,demo,cases,generator,assessments,cohorts,candidates,reports,review_queue,calibration,submissions,governance,ops}'::text[] AND array_position(portal_features, NULL) IS NULL);

ALTER TABLE memberships ADD COLUMN password_hash TEXT;

ALTER TABLE memberships ADD COLUMN password_set_at TIMESTAMP WITH TIME ZONE;

ALTER TABLE memberships ADD COLUMN last_signed_in_at TIMESTAMP WITH TIME ZONE;

ALTER TABLE memberships ADD COLUMN auth_version INTEGER DEFAULT '0' NOT NULL;

ALTER TABLE memberships ADD CONSTRAINT uq_memberships_tenant_id_id UNIQUE (tenant_id, id);

CREATE UNIQUE INDEX uq_memberships_ws23_user ON memberships (tenant_id, user_id) WHERE role IN ('org_admin', 'org_staff');

ALTER TABLE memberships ADD CONSTRAINT ck_memberships_password_pair CHECK ((password_hash IS NULL) = (password_set_at IS NULL));

ALTER TABLE memberships ADD CONSTRAINT ck_memberships_auth_version CHECK (auth_version >= 0);

CREATE TABLE staff_setup_tokens (
    id VARCHAR(36) NOT NULL, 
    tenant_id VARCHAR(100) NOT NULL, 
    membership_id VARCHAR(36) NOT NULL, 
    token_hash VARCHAR(64) NOT NULL, 
    created_by VARCHAR(100) NOT NULL, 
    created_by_actor_type VARCHAR(16) NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    consumed_at TIMESTAMP WITH TIME ZONE, 
    revoked_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (id), 
    CONSTRAINT fk_staff_setup_tokens_tenant_membership FOREIGN KEY(tenant_id, membership_id) REFERENCES memberships (tenant_id, id) ON DELETE RESTRICT, 
    CONSTRAINT ck_staff_setup_tokens_expiry CHECK (expires_at > created_at), 
    CONSTRAINT ck_staff_setup_tokens_actor CHECK (created_by_actor_type IN ('staff', 'operator')), 
    UNIQUE (token_hash)
);

CREATE INDEX ix_staff_setup_tokens_tenant_id ON staff_setup_tokens (tenant_id);

CREATE INDEX ix_staff_setup_tokens_tenant_membership ON staff_setup_tokens (tenant_id, membership_id);

CREATE UNIQUE INDEX uq_staff_setup_tokens_unused ON staff_setup_tokens (tenant_id, membership_id) WHERE consumed_at IS NULL AND revoked_at IS NULL;

ALTER TABLE "staff_setup_tokens" ENABLE ROW LEVEL SECURITY;

ALTER TABLE "staff_setup_tokens" FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant_access ON staff_setup_tokens USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')) WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), ''));

CREATE POLICY setup_digest_select ON staff_setup_tokens FOR SELECT USING (token_hash = NULLIF(current_setting('app.staff_setup_digest', true), ''));

DO $$ DECLARE r text; BEGIN
        FOREACH r IN ARRAY ARRAY['aiw_app', 'aiw_app_test'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON staff_setup_tokens TO %I', r);
            END IF;
        END LOOP;
    END $$;

UPDATE alembic_version SET version_num='20260930_0001_ws23_org_portal' WHERE alembic_version.version_num = '20260811_0001';

-- Running upgrade 20260930_0001_ws23_org_portal -> 20260930_0002_employee_links

ALTER TABLE organizations ADD COLUMN is_scenario_library BOOLEAN DEFAULT false NOT NULL;

CREATE UNIQUE INDEX uq_organization_scenario_library ON organizations (is_scenario_library) WHERE is_scenario_library;

CREATE TABLE scenario_registrations (
        id varchar(36) PRIMARY KEY, library_tenant_id varchar(100) NOT NULL,
        slug varchar(120) NOT NULL UNIQUE, availability varchar(16) NOT NULL,
        organization_id varchar(100) REFERENCES organizations(id),
        CONSTRAINT fk_scenario_library_family FOREIGN KEY (library_tenant_id,id) REFERENCES task_families(tenant_id,id),
        CONSTRAINT ck_scenario_availability CHECK ((availability='all' AND organization_id IS NULL) OR (availability='restricted' AND organization_id IS NOT NULL)));

CREATE TABLE scenario_assignments (
        id varchar(36) PRIMARY KEY, tenant_id varchar(100) NOT NULL,
        scenario_id varchar(36) NOT NULL REFERENCES scenario_registrations(id),
        scenario_slug varchar(120) NOT NULL, scenario_name varchar(255) NOT NULL,
        source_version integer NOT NULL, task_family_id varchar(36) NOT NULL, run_id varchar(36) NOT NULL,
        task_count integer NOT NULL, total_minutes integer,
        assigned_by varchar(255) NOT NULL, assigned_at timestamptz NOT NULL, removed_at timestamptz,
        idempotency_key varchar(128) NOT NULL,
        CONSTRAINT uq_scenario_assignments_tenant_id_id UNIQUE (tenant_id,id),
        CONSTRAINT uq_scenario_assignment_retry UNIQUE (tenant_id,idempotency_key),
        CONSTRAINT fk_assignment_family FOREIGN KEY (tenant_id,task_family_id) REFERENCES task_families(tenant_id,id),
        CONSTRAINT fk_assignment_run FOREIGN KEY (tenant_id,run_id) REFERENCES assessment_runs(tenant_id,id));

CREATE UNIQUE INDEX uq_scenario_assignment_active ON scenario_assignments (tenant_id, scenario_id) WHERE removed_at IS NULL;

CREATE TABLE employee_upload_batches (
        id varchar(36) PRIMARY KEY, tenant_id varchar(100) NOT NULL,
        assignment_id varchar(36) NOT NULL, scenario_id varchar(36) NOT NULL REFERENCES scenario_registrations(id),
        scenario_name varchar(255) NOT NULL, run_id varchar(36) NOT NULL,
        file_name varchar(255) NOT NULL, uploaded_by varchar(255) NOT NULL, created_at timestamptz NOT NULL,
        links_issued integer NOT NULL, skipped_duplicate_count integer NOT NULL, skipped_other_domain_count integer NOT NULL,
        idempotency_key varchar(128) NOT NULL, request_hash varchar(64) NOT NULL,
        CONSTRAINT uq_employee_batches_tenant_id_id UNIQUE (tenant_id,id),
        CONSTRAINT uq_employee_batch_retry UNIQUE (tenant_id,idempotency_key),
        CONSTRAINT fk_employee_batch_assignment FOREIGN KEY (tenant_id,assignment_id) REFERENCES scenario_assignments(tenant_id,id),
        CONSTRAINT fk_employee_batch_run FOREIGN KEY (tenant_id,run_id) REFERENCES assessment_runs(tenant_id,id));

CREATE TABLE employee_links (
        participant_id varchar(36) PRIMARY KEY, tenant_id varchar(100) NOT NULL,
        batch_id varchar(36) NOT NULL, email varchar(255) NOT NULL, row_number integer NOT NULL,
        CONSTRAINT uq_employee_email_first_batch UNIQUE (tenant_id,email),
        CONSTRAINT fk_employee_link_participant FOREIGN KEY (tenant_id,participant_id) REFERENCES assessment_participants(tenant_id,id),
        CONSTRAINT fk_employee_link_batch FOREIGN KEY (tenant_id,batch_id) REFERENCES employee_upload_batches(tenant_id,id));

CREATE INDEX ix_scenario_assignments_tenant_id ON scenario_assignments (tenant_id);

ALTER TABLE scenario_assignments ENABLE ROW LEVEL SECURITY;

ALTER TABLE scenario_assignments FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant_access ON scenario_assignments USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')) WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), ''));

CREATE INDEX ix_employee_upload_batches_tenant_id ON employee_upload_batches (tenant_id);

ALTER TABLE employee_upload_batches ENABLE ROW LEVEL SECURITY;

ALTER TABLE employee_upload_batches FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant_access ON employee_upload_batches USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')) WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), ''));

CREATE INDEX ix_employee_links_tenant_id ON employee_links (tenant_id);

ALTER TABLE employee_links ENABLE ROW LEVEL SECURITY;

ALTER TABLE employee_links FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant_access ON employee_links USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')) WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), ''));

ALTER TABLE scenario_registrations ENABLE ROW LEVEL SECURITY;

ALTER TABLE scenario_registrations FORCE ROW LEVEL SECURITY;

CREATE POLICY operator_access ON scenario_registrations USING (current_setting('app.actor_type', true) IN ('operator','platform_operator')) WITH CHECK (current_setting('app.actor_type', true) IN ('operator','platform_operator'));

DO $$ DECLARE r text; BEGIN
        FOREACH r IN ARRAY ARRAY['aiw_app','aiw_app_test'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=r) THEN
                EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON scenario_registrations,scenario_assignments,employee_upload_batches,employee_links TO %I',r);
            END IF;
        END LOOP;
    END $$;

UPDATE alembic_version SET version_num='20260930_0002_employee_links' WHERE alembic_version.version_num = '20260930_0001_ws23_org_portal';

-- Running upgrade 20260930_0002_employee_links -> 20260930_0003_scenario_refs

ALTER TABLE scenario_assignments DROP CONSTRAINT scenario_assignments_scenario_id_fkey;

ALTER TABLE employee_upload_batches DROP CONSTRAINT employee_upload_batches_scenario_id_fkey;

UPDATE alembic_version SET version_num='20260930_0003_scenario_refs' WHERE alembic_version.version_num = '20260930_0002_employee_links';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20260930_0003_scenario_refs']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20260811_0001 before this one-shot';
    END IF;
END $$;

COMMIT;
