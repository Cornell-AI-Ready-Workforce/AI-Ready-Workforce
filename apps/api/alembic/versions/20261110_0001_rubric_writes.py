"""Rubric writes require the owning tenant; every tenant still reads global (NULL-owner) rubrics."""
from alembic import op
import sqlalchemy as sa

revision = "20261110_0001_rubric_writes"
down_revision = "20261107_0001_thought_heading"
branch_labels = None
depends_on = None

_CURRENT_TENANT = "nullif(current_setting('app.current_tenant_id', true), '')::text"
_OWNED = f"owner_tenant_id = {_CURRENT_TENANT}"
# The baseline predicate, which also admits rows with no owner.
_OWNED_OR_GLOBAL = (
    f"({_CURRENT_TENANT} IS NOT NULL AND "
    f"(owner_tenant_id IS NULL OR owner_tenant_id = {_CURRENT_TENANT}))"
)

# Counts global rubrics, then refuses while a task family references one: activation and
# scenario push refuse such a family. rubric-write-policies.sql holds the same text.
GUARD_SQL = r"""
DO $$
DECLARE
    tenant text;
    previous_tenant text := current_setting('app.current_tenant_id', true);
    global_ids text[];
    families bigint := 0;
BEGIN
    -- The SELECT policy shows global rubrics to any non-empty tenant setting. This value owns no row.
    PERFORM set_config('app.current_tenant_id', 'rubric-write-policies', true);
    SELECT COALESCE(array_agg(id), '{}') INTO global_ids FROM public.rubrics WHERE owner_tenant_id IS NULL;
    RAISE NOTICE USING MESSAGE = 'rubric-write-policies: ' || cardinality(global_ids) || ' rubrics have owner_tenant_id NULL';
    -- An isolated data plane has no organizations rows; Alembic binds its tenant (migration_tenant_id).
    FOR tenant IN SELECT id FROM public.organizations UNION SELECT bound FROM (
            SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '') AS bound) AS b
            WHERE bound IS NOT NULL ORDER BY 1 LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        families := families + (SELECT count(*) FROM public.task_families AS f WHERE f.tenant_id = tenant
            AND (f.rubric_id = ANY(global_ids) OR EXISTS (
                SELECT 1 FROM json_array_elements(CASE WHEN json_typeof(f.flow_config->'attempts') = 'array'
                    THEN f.flow_config->'attempts' ELSE '[]'::json END) AS a
                WHERE a->>'rubric_id' = ANY(global_ids))));
    END LOOP;
    PERFORM set_config('app.current_tenant_id', COALESCE(previous_tenant, ''), true);
    IF families > 0 THEN
        RAISE EXCEPTION USING MESSAGE = 'rubric-write-policies: ' || families || ' task families reference one of '
            || cardinality(global_ids) || ' rubrics with owner_tenant_id NULL; nothing changed';
    END IF;
END $$;
"""


def _set_write_policies(predicate: str) -> None:
    op.execute(f'ALTER POLICY "rubric_tenant_insert" ON "rubrics" WITH CHECK ({predicate})')
    op.execute(f'ALTER POLICY "rubric_tenant_update" ON "rubrics" USING ({predicate}) WITH CHECK ({predicate})')
    op.execute(f'ALTER POLICY "rubric_tenant_delete" ON "rubrics" USING ({predicate})')


def upgrade():
    # tenant_migration binds the tenant of an isolated data plane; the shared plane binds none.
    config = op.get_context().config
    tenant = config.attributes.get("migration_tenant_id") if config is not None else None
    op.execute(sa.text("SELECT set_config('aiw.migration_tenant_id', :tenant, true)").bindparams(tenant=tenant or ""))
    op.execute(GUARD_SQL)
    _set_write_policies(_OWNED)


def downgrade():
    _set_write_policies(_OWNED_OR_GLOBAL)
