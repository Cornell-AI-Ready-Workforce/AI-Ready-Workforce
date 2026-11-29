-- Rubric write policies: 20261107_0001_thought_heading -> 20261110_0001_rubric_writes.
-- INSERT, UPDATE and DELETE on rubrics require owner_tenant_id to equal the current tenant. SELECT is unchanged:
-- a tenant still reads its own rubrics and global rubrics (owner_tenant_id NULL). No row changes.
-- Prints the count of global rubrics, then refuses and changes nothing while a task family references one.
-- Apply before the roll. The policy binds the previous and the new images the same way.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261107_0001_thought_heading']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261107_0001_thought_heading before this one-shot';
    END IF;
END $$;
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

ALTER POLICY "rubric_tenant_insert" ON public.rubrics
    WITH CHECK (owner_tenant_id = nullif(current_setting('app.current_tenant_id', true), '')::text);
ALTER POLICY "rubric_tenant_update" ON public.rubrics
    USING (owner_tenant_id = nullif(current_setting('app.current_tenant_id', true), '')::text)
    WITH CHECK (owner_tenant_id = nullif(current_setting('app.current_tenant_id', true), '')::text);
ALTER POLICY "rubric_tenant_delete" ON public.rubrics
    USING (owner_tenant_id = nullif(current_setting('app.current_tenant_id', true), '')::text);

UPDATE alembic_version SET version_num='20261110_0001_rubric_writes' WHERE version_num='20261107_0001_thought_heading';

COMMIT;

-- Reverse (restores the baseline write policies, with either image; after job-idempotency.sql, run its reverse first):
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- SET LOCAL statement_timeout = '60s';
-- DO $$ BEGIN
--     IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261110_0001_rubric_writes']::varchar[] THEN
--         RAISE EXCEPTION 'alembic_version was not 20261110_0001_rubric_writes before this one-shot';
--     END IF;
-- END $$;
-- ALTER POLICY "rubric_tenant_insert" ON public.rubrics
--     WITH CHECK (nullif(current_setting('app.current_tenant_id', true), '')::text IS NOT NULL AND (owner_tenant_id IS NULL OR owner_tenant_id = nullif(current_setting('app.current_tenant_id', true), '')::text));
-- ALTER POLICY "rubric_tenant_update" ON public.rubrics
--     USING (nullif(current_setting('app.current_tenant_id', true), '')::text IS NOT NULL AND (owner_tenant_id IS NULL OR owner_tenant_id = nullif(current_setting('app.current_tenant_id', true), '')::text))
--     WITH CHECK (nullif(current_setting('app.current_tenant_id', true), '')::text IS NOT NULL AND (owner_tenant_id IS NULL OR owner_tenant_id = nullif(current_setting('app.current_tenant_id', true), '')::text));
-- ALTER POLICY "rubric_tenant_delete" ON public.rubrics
--     USING (nullif(current_setting('app.current_tenant_id', true), '')::text IS NOT NULL AND (owner_tenant_id IS NULL OR owner_tenant_id = nullif(current_setting('app.current_tenant_id', true), '')::text));
-- UPDATE alembic_version SET version_num='20261107_0001_thought_heading' WHERE version_num='20261110_0001_rubric_writes';
-- COMMIT;
