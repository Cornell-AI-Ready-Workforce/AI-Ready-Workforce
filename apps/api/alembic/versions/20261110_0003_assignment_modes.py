"""Pinned and follow-latest assignments with historical copy provenance (L599, L600)."""
from alembic import op
import sqlalchemy as sa

revision = '20261110_0003_assignment_modes'
down_revision = '20261110_0002_job_idempotency'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('scenario_assignments', sa.Column('mode', sa.Text(), nullable=False, server_default='pinned'))
    op.create_check_constraint('ck_scenario_assignment_mode', 'scenario_assignments', "mode IN ('pinned','follow_latest')")
    op.create_table('scenario_copies',
        sa.Column('tenant_id', sa.String(100), primary_key=True),
        sa.Column('task_family_id', sa.String(36), primary_key=True),
        sa.Column('assignment_id', sa.String(36), nullable=False),
        sa.Column('source_version', sa.Integer(), nullable=False),
        sa.Column('family_version', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_by', sa.String(255), nullable=False),
        sa.ForeignKeyConstraint(['tenant_id', 'assignment_id'], ['scenario_assignments.tenant_id', 'scenario_assignments.id'],
                                name='fk_scenario_copy_assignment'))
    op.create_index('ix_scenario_copies_tenant_id', 'scenario_copies', ['tenant_id'])
    op.execute('ALTER TABLE "scenario_copies" ENABLE ROW LEVEL SECURITY')
    op.execute('ALTER TABLE "scenario_copies" FORCE ROW LEVEL SECURITY')
    predicate = "tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')"
    op.execute(f'CREATE POLICY tenant_access ON scenario_copies USING ({predicate}) WITH CHECK ({predicate})')
    config = op.get_context().config
    tenant = config.attributes.get('migration_tenant_id') if config is not None else None
    op.execute(sa.text("SELECT set_config('aiw.migration_tenant_id', :tenant, true)").bindparams(tenant=tenant or ''))
    # Forced RLS applies to migration owners too; isolated planes have no registry rows.
    op.execute("""DO $$ DECLARE tenant text;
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
    END $$""")
    op.execute("""DO $$ DECLARE r text; BEGIN
        FOREACH r IN ARRAY ARRAY['aiw_app','aiw_app_test'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=r) THEN
                EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON scenario_copies TO %I',r);
            END IF;
        END LOOP;
    END $$""")


def downgrade():
    db = op.get_bind()
    config = op.get_context().config
    bound = config.attributes.get('migration_tenant_id') if config is not None else None
    previous = db.scalar(sa.text("SELECT current_setting('app.current_tenant_id', true)"))
    tenants = db.scalars(sa.text('SELECT id FROM organizations UNION SELECT CAST(:bound AS text) WHERE CAST(:bound AS text) IS NOT NULL'),
                         {'bound': bound}).all()
    for tenant in tenants:
        db.execute(sa.text("SELECT set_config('app.current_tenant_id', :tenant, true)"), {'tenant': tenant})
        nondefault = db.scalar(sa.text('''SELECT EXISTS (SELECT 1 FROM scenario_assignments WHERE mode <> 'pinned')
            OR EXISTS (SELECT 1 FROM scenario_copies c LEFT JOIN (
                SELECT DISTINCT ON (tenant_id, task_family_id) * FROM scenario_assignments
                ORDER BY tenant_id, task_family_id, assigned_at, id
            ) a ON a.tenant_id = c.tenant_id AND a.task_family_id = c.task_family_id
            WHERE (c.assignment_id, c.source_version, c.family_version, c.created_at, c.created_by)
                IS DISTINCT FROM (a.id, a.source_version, a.source_version, a.assigned_at, a.assigned_by))'''))
        if nondefault:
            raise RuntimeError('Refusing to discard populated assignment modes or non-backfill copy provenance')
    db.execute(sa.text("SELECT set_config('app.current_tenant_id', :tenant, true)"), {'tenant': previous or ''})
    op.drop_table('scenario_copies')
    op.drop_constraint('ck_scenario_assignment_mode', 'scenario_assignments')
    op.drop_column('scenario_assignments', 'mode')
