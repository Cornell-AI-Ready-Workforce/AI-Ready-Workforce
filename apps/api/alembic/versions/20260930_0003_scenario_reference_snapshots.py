"""Keep library identities as snapshots so tenant data planes are self-contained."""
from alembic import op

revision = '20260930_0003_scenario_refs'
down_revision = '20260930_0002_employee_links'
branch_labels = None
depends_on = None


def upgrade():
    for table in ('scenario_assignments', 'employee_upload_batches'):
        op.drop_constraint(f'{table}_scenario_id_fkey', table, type_='foreignkey')


def downgrade():
    for table in ('scenario_assignments', 'employee_upload_batches'):
        op.create_foreign_key(f'{table}_scenario_id_fkey', table, 'scenario_registrations', ['scenario_id'], ['id'])
