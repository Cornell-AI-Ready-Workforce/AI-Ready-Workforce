-- Rubric owner backfill, step 2 of 2: gives each global rubric (owner_tenant_id NULL) to the one tenant that uses it.
-- A tenant uses a rubric when one of its task families references it, as the family rubric or as an attempt rubric, or
-- when one of its open jobs names it in the request. Only these references load the rubric row at run time. Requires
-- 20261107_0001_thought_heading and keeps alembic_version. Refuses and changes nothing while a global rubric is used in
-- several tenants or in a tenant outside organizations and the bound tenant. The family census lifts FORCE ROW LEVEL
-- SECURITY on task_families inside this transaction (as family-version-counter.sql does) and sets it again before any
-- write; a refusal rolls it back. The runbook, with the reverse, is rubric-owner-backfill.md.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num = '20261107_0001_thought_heading') <> 1
            FROM alembic_version) THEN
        RAISE EXCEPTION 'alembic_version was not 20261107_0001_thought_heading before this one-shot';
    END IF;
END $$;

DO $$
DECLARE
    tenant text;
    previous_tenant text := current_setting('app.current_tenant_id', true);
    inventory text[];
    global_ids text[];
    ref_rubric text[];
    ref_tenant text[];
    pick record;
    locked integer;
    shared integer := 0;
    outside integer := 0;
    changed integer := 0;
    updated integer;
BEGIN
    -- Only the table owner sees every row once FORCE is lifted; any other role would take a partial census.
    IF NOT pg_has_role(current_user, (SELECT relowner FROM pg_class WHERE oid = 'public.task_families'::regclass),
            'USAGE') THEN
        RAISE EXCEPTION 'rubric-owner-backfill: the role does not own task_families; nothing changed';
    END IF;
    -- SHARE on job_runs and ACCESS EXCLUSIVE on task_families until COMMIT: no job and no family write commits between
    -- the census and the updates. Job inserts, claims and lease updates wait for the run, as in job-idempotency.sql.
    LOCK TABLE public.job_runs IN SHARE MODE;
    ALTER TABLE public.task_families NO FORCE ROW LEVEL SECURITY;
    -- The baseline policies show and lock global rubrics for any non-empty tenant setting. This value owns no row.
    PERFORM set_config('app.current_tenant_id', 'rubric-owner-backfill', true);
    SELECT COALESCE(array_agg(id ORDER BY id), '{}') INTO global_ids FROM public.rubrics WHERE owner_tenant_id IS NULL;
    -- The lock keeps an activation or push from changing a global rubric until this transaction ends. A row that the
    -- UPDATE policy hides from this role cannot be locked; then the count differs and nothing changes.
    SELECT count(*) INTO locked FROM (SELECT id FROM public.rubrics WHERE id = ANY(global_ids) AND owner_tenant_id IS NULL
        ORDER BY id FOR UPDATE) AS g;
    IF locked <> cardinality(global_ids) THEN
        RAISE EXCEPTION USING MESSAGE = 'rubric-owner-backfill: locked ' || locked || ' of ' || cardinality(global_ids)
            || ' global rubrics; nothing changed';
    END IF;
    -- Census of every family in every tenant. The same references as the guard in rubric-write-policies.sql.
    SELECT COALESCE(array_agg(u.r ORDER BY u.r, u.t), '{}'), COALESCE(array_agg(u.t ORDER BY u.r, u.t), '{}')
        INTO ref_rubric, ref_tenant FROM (SELECT DISTINCT g.id AS r, f.tenant_id AS t FROM unnest(global_ids) AS g(id)
            JOIN public.task_families AS f ON f.rubric_id = g.id OR EXISTS (
                SELECT 1 FROM json_array_elements(CASE WHEN json_typeof(f.flow_config->'attempts') = 'array'
                    THEN f.flow_config->'attempts' ELSE '[]'::json END) AS a
                WHERE a->>'rubric_id' = g.id)) AS u;
    ALTER TABLE public.task_families FORCE ROW LEVEL SECURITY;
    -- An isolated data plane has no organizations rows; Alembic binds its tenant (migration_tenant_id).
    SELECT COALESCE(array_agg(id ORDER BY id), '{}') INTO inventory FROM (SELECT id FROM public.organizations
        UNION SELECT bound FROM (SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '') AS bound) AS b
        WHERE bound IS NOT NULL) AS i;
    -- A generation job loads attempts[].rubric_id from its request when it runs (generate_job_materials). Jobs stay
    -- under forced RLS; job_dispatch_summary keeps a row for each tenant that ever had a job.
    FOR tenant IN SELECT unnest(inventory) UNION SELECT tenant_id FROM public.job_dispatch_summary ORDER BY 1 LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        FOR pick IN SELECT g.id FROM unnest(global_ids) AS g(id) WHERE EXISTS (
                SELECT 1 FROM public.job_runs AS j WHERE j.tenant_id = tenant
                    AND j.status IN ('pending', 'running', 'retrying')
                    AND strpos(CAST(j.request_payload AS text), g.id) > 0) LOOP
            ref_rubric := ref_rubric || pick.id;
            ref_tenant := ref_tenant || tenant;
        END LOOP;
    END LOOP;
    FOR pick IN SELECT r, string_agg(DISTINCT t, ', ' ORDER BY t) AS tenants FROM unnest(ref_rubric, ref_tenant) AS u(r, t)
            GROUP BY r HAVING count(DISTINCT t) > 1 ORDER BY r LOOP
        shared := shared + 1;
        RAISE NOTICE USING MESSAGE = 'rubric-owner-backfill: rubric ' || pick.r || ' has families or open jobs in tenants '
            || pick.tenants;
    END LOOP;
    SELECT count(DISTINCT t) INTO outside FROM unnest(ref_rubric, ref_tenant) AS u(r, t) WHERE t <> ALL(inventory);
    FOR pick IN SELECT DISTINCT r, t FROM unnest(ref_rubric, ref_tenant) AS u(r, t) WHERE t <> ALL(inventory)
            ORDER BY r, t LOOP
        RAISE NOTICE USING MESSAGE = 'rubric-owner-backfill: rubric ' || pick.r || ' has families or open jobs in tenant '
            || pick.t || ', which is not in organizations or the bound tenant';
    END LOOP;
    IF shared + outside > 0 THEN
        RAISE EXCEPTION USING MESSAGE = 'rubric-owner-backfill: ' || shared || ' rubrics in several tenants, ' || outside
            || ' tenants outside the inventory; nothing changed';
    END IF;
    FOR pick IN SELECT DISTINCT r, t FROM unnest(ref_rubric, ref_tenant) AS u(r, t) ORDER BY r LOOP
        -- The baseline policies let the tenant write a NULL-owner row and require it as the new owner.
        PERFORM set_config('app.current_tenant_id', pick.t, true);
        UPDATE public.rubrics SET owner_tenant_id = pick.t WHERE id = pick.r AND owner_tenant_id IS NULL;
        GET DIAGNOSTICS updated = ROW_COUNT;
        IF updated <> 1 THEN
            RAISE EXCEPTION USING MESSAGE = 'rubric-owner-backfill: rubric ' || pick.r || ' did not change for tenant '
                || pick.t || '; nothing changed';
        END IF;
        changed := changed + 1;
        RAISE NOTICE USING MESSAGE = 'rubric-owner-backfill: rubric ' || pick.r || ' -> ' || pick.t;
    END LOOP;
    PERFORM set_config('app.current_tenant_id', COALESCE(previous_tenant, ''), true);
    RAISE NOTICE USING MESSAGE = 'rubric-owner-backfill: ' || changed || ' rubrics changed, '
        || (cardinality(global_ids) - changed) || ' left global' || CASE WHEN changed = 0 THEN '; nothing to change' ELSE '' END;
END $$;
COMMIT;
