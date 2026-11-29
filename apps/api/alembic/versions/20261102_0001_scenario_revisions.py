"""Append-only scenario bundle revisions for library scenarios."""
from alembic import op
import sqlalchemy as sa

revision = '20261102_0001_scenario_revs'
down_revision = '20261102_0002_operator_api_keys'
branch_labels = None
depends_on = None

TENANT_OWNED_TABLES = ('scenario_revisions',)


def upgrade():
    op.execute('''CREATE TABLE scenario_revisions (
        id varchar(36) PRIMARY KEY, tenant_id varchar(100) NOT NULL,
        task_family_id varchar(36) NOT NULL, version integer NOT NULL, digest varchar(64) NOT NULL,
        bundle text NOT NULL, actor_subject varchar(255) NOT NULL, created_at timestamptz NOT NULL,
        reverted_from_version integer, import_idempotency_key varchar(128), import_fingerprint varchar(64),
        CONSTRAINT uq_scenario_revisions_tenant_id_id UNIQUE (tenant_id,id),
        CONSTRAINT uq_scenario_revision_version UNIQUE (tenant_id,task_family_id,version),
        CONSTRAINT fk_scenario_revision_family FOREIGN KEY (tenant_id,task_family_id) REFERENCES task_families(tenant_id,id),
        CONSTRAINT ck_scenario_revision_version CHECK (version >= 1),
        CONSTRAINT ck_scenario_revision_import CHECK ((import_idempotency_key IS NULL) = (import_fingerprint IS NULL)))''')
    op.create_index('uq_scenario_revision_import_key', 'scenario_revisions', ['tenant_id', 'import_idempotency_key'],
                    unique=True, postgresql_where=sa.text('import_idempotency_key IS NOT NULL'))
    for table in TENANT_OWNED_TABLES:
        op.create_index(f'ix_{table}_tenant_id', table, ['tenant_id'])
        op.execute(f'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY')
        op.execute(f'ALTER TABLE {table} FORCE ROW LEVEL SECURITY')
    # Library staff share the tenant, so the policies also require an operator actor.
    # Append-only: no UPDATE or DELETE policy, and the runtime roles lose both privileges.
    predicate = ("tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '') "
                 "AND current_setting('app.actor_type', true) IN ('operator','platform_operator')")
    op.execute(f'CREATE POLICY operator_read ON scenario_revisions FOR SELECT USING ({predicate})')
    op.execute(f'CREATE POLICY operator_append ON scenario_revisions FOR INSERT WITH CHECK ({predicate})')
    op.execute("""DO $$ DECLARE r text; BEGIN
        FOREACH r IN ARRAY ARRAY['aiw_app','aiw_app_test'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=r) THEN
                EXECUTE format('GRANT SELECT, INSERT ON scenario_revisions TO %I',r);
                EXECUTE format('REVOKE UPDATE, DELETE ON scenario_revisions FROM %I',r);
            END IF;
        END LOOP;
    END $$""")


def downgrade():
    # Forced RLS hides every row from the owner; lift it so the emptiness check sees them.
    op.execute('ALTER TABLE scenario_revisions NO FORCE ROW LEVEL SECURITY')
    if op.get_bind().scalar(sa.text('SELECT EXISTS (SELECT 1 FROM scenario_revisions)')):
        raise RuntimeError('Refusing to discard populated scenario revision history')
    op.drop_table('scenario_revisions')
