"""Library catalog, immutable scenario assignments, and employee invitations."""
from alembic import op
import sqlalchemy as sa

revision = '20260930_0002_employee_links'
down_revision = '20260930_0001_ws23_org_portal'
branch_labels = None
depends_on = None

TENANT_OWNED_TABLES = ('scenario_assignments', 'employee_upload_batches', 'employee_links')


def upgrade():
    op.add_column('organizations', sa.Column('is_scenario_library', sa.Boolean(), nullable=False, server_default=sa.text('false')))
    op.create_index('uq_organization_scenario_library', 'organizations', ['is_scenario_library'], unique=True, postgresql_where=sa.text('is_scenario_library'))
    op.execute('''CREATE TABLE scenario_registrations (
        id varchar(36) PRIMARY KEY, library_tenant_id varchar(100) NOT NULL,
        slug varchar(120) NOT NULL UNIQUE, availability varchar(16) NOT NULL,
        organization_id varchar(100) REFERENCES organizations(id),
        CONSTRAINT fk_scenario_library_family FOREIGN KEY (library_tenant_id,id) REFERENCES task_families(tenant_id,id),
        CONSTRAINT ck_scenario_availability CHECK ((availability='all' AND organization_id IS NULL) OR (availability='restricted' AND organization_id IS NOT NULL)))''')
    op.execute('''CREATE TABLE scenario_assignments (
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
        CONSTRAINT fk_assignment_run FOREIGN KEY (tenant_id,run_id) REFERENCES assessment_runs(tenant_id,id))''')
    op.create_index('uq_scenario_assignment_active','scenario_assignments',['tenant_id','scenario_id'],unique=True,postgresql_where=sa.text('removed_at IS NULL'))
    op.execute('''CREATE TABLE employee_upload_batches (
        id varchar(36) PRIMARY KEY, tenant_id varchar(100) NOT NULL,
        assignment_id varchar(36) NOT NULL, scenario_id varchar(36) NOT NULL REFERENCES scenario_registrations(id),
        scenario_name varchar(255) NOT NULL, run_id varchar(36) NOT NULL,
        file_name varchar(255) NOT NULL, uploaded_by varchar(255) NOT NULL, created_at timestamptz NOT NULL,
        links_issued integer NOT NULL, skipped_duplicate_count integer NOT NULL, skipped_other_domain_count integer NOT NULL,
        idempotency_key varchar(128) NOT NULL, request_hash varchar(64) NOT NULL,
        CONSTRAINT uq_employee_batches_tenant_id_id UNIQUE (tenant_id,id),
        CONSTRAINT uq_employee_batch_retry UNIQUE (tenant_id,idempotency_key),
        CONSTRAINT fk_employee_batch_assignment FOREIGN KEY (tenant_id,assignment_id) REFERENCES scenario_assignments(tenant_id,id),
        CONSTRAINT fk_employee_batch_run FOREIGN KEY (tenant_id,run_id) REFERENCES assessment_runs(tenant_id,id))''')
    op.execute('''CREATE TABLE employee_links (
        participant_id varchar(36) PRIMARY KEY, tenant_id varchar(100) NOT NULL,
        batch_id varchar(36) NOT NULL, email varchar(255) NOT NULL, row_number integer NOT NULL,
        CONSTRAINT uq_employee_email_first_batch UNIQUE (tenant_id,email),
        CONSTRAINT fk_employee_link_participant FOREIGN KEY (tenant_id,participant_id) REFERENCES assessment_participants(tenant_id,id),
        CONSTRAINT fk_employee_link_batch FOREIGN KEY (tenant_id,batch_id) REFERENCES employee_upload_batches(tenant_id,id))''')
    for table in TENANT_OWNED_TABLES:
        op.create_index(f'ix_{table}_tenant_id',table,['tenant_id'])
        op.execute(f'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY')
        op.execute(f'ALTER TABLE {table} FORCE ROW LEVEL SECURITY')
        predicate = "tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')"
        op.execute(f'CREATE POLICY tenant_access ON {table} USING ({predicate}) WITH CHECK ({predicate})')
    op.execute('ALTER TABLE scenario_registrations ENABLE ROW LEVEL SECURITY')
    op.execute('ALTER TABLE scenario_registrations FORCE ROW LEVEL SECURITY')
    predicate = "current_setting('app.actor_type', true) IN ('operator','platform_operator')"
    op.execute(f'CREATE POLICY operator_access ON scenario_registrations USING ({predicate}) WITH CHECK ({predicate})')
    op.execute("""DO $$ DECLARE r text; BEGIN
        FOREACH r IN ARRAY ARRAY['aiw_app','aiw_app_test'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=r) THEN
                EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON scenario_registrations,scenario_assignments,employee_upload_batches,employee_links TO %I',r);
            END IF;
        END LOOP;
    END $$""")


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM scenario_registrations) OR EXISTS (SELECT 1 FROM organizations WHERE is_scenario_library)')):
        raise RuntimeError('Refusing to discard populated WS23 scenario data')
    for table in ('employee_links','employee_upload_batches','scenario_assignments','scenario_registrations'):
        op.drop_table(table)
    op.drop_index('uq_organization_scenario_library',table_name='organizations')
    op.drop_column('organizations','is_scenario_library')
