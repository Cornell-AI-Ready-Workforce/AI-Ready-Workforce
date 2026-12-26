-- Rubric owner backfill, step 1 of 2: read only, ends in ROLLBACK. For each global rubric (owner_tenant_id NULL),
-- lists per tenant the task families that reference it and counts every other stored reference. NOTICE lines hold
-- ids, versions, statuses and counts only. It sees registered tenants only: it cannot lift FORCE ROW LEVEL SECURITY in a
-- read-only transaction. The backfill counts families in every tenant. The runbook is rubric-owner-backfill.md.
-- Accepts 20261107_0001_thought_heading,
-- 20261110_0001_rubric_writes,
-- 20261110_0002_job_idempotency,
-- 20261110_0003_assignment_modes,
-- 20261111_0001_judge_checkpoints,
-- 20261115_0001_score_promotions,
-- 20261113_0001_call_metrics, or 20261202_0001_query_indexes and the job constraint and dispatch revisions.
BEGIN;
SET TRANSACTION READ ONLY;
-- Read only: no lock blocks a writer. Session snapshots are read as text, which costs more than the 60s default.
SET LOCAL statement_timeout = '300s';

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN (
                '20261107_0001_thought_heading',
                '20261110_0001_rubric_writes',
                '20261110_0002_job_idempotency',
                '20261110_0003_assignment_modes',
                '20261111_0001_judge_checkpoints',
                '20261115_0001_score_promotions',
                '20261113_0001_call_metrics',
                '20261202_0001_query_indexes',
                '20261209_0001_job_status_checks',
                '20261209_0002_job_attempt_rules',
                '20261209_0003_dispatch_summary',
                '20261217_0001_tryout_keys',
                '20261218_0001_result_per_run',
                '20261225_0001_queue_indexes'
            )) <> 1 FROM alembic_version) THEN
        RAISE EXCEPTION USING MESSAGE = 'alembic_version was not one of '
            || '20261107_0001_thought_heading, '
            || '20261110_0001_rubric_writes, '
            || '20261110_0002_job_idempotency, '
            || '20261110_0003_assignment_modes, '
            || '20261111_0001_judge_checkpoints, '
            || '20261115_0001_score_promotions, '
            || '20261113_0001_call_metrics, '
            || '20261202_0001_query_indexes, '
            || '20261209_0001_job_status_checks, '
            || '20261209_0002_job_attempt_rules, '
            || '20261209_0003_dispatch_summary, '
            || '20261217_0001_tryout_keys, '
            || '20261218_0001_result_per_run, '
            || '20261225_0001_queue_indexes before this one-shot';
    END IF;
END $$;

DO $$
DECLARE
    tenant text;
    ref record;
    rubric record;
    global_ids text[];
    ref_rubric text[] := '{}';
    ref_family boolean[] := '{}';
    ref_line text[] := '{}';
    family_tenants integer;
    any_tenants integer;
    by_family integer[] := '{0,0,0}';
    by_any integer[] := '{0,0,0}';
BEGIN
    -- The SELECT policy shows global rubrics to any non-empty tenant setting. This value owns no row.
    PERFORM set_config('app.current_tenant_id', 'rubric-global-read', true);
    -- scenario_revisions shows rows only to an operator actor. Local to this read-only transaction.
    PERFORM set_config('app.actor_type', 'platform_operator', true);
    SELECT COALESCE(array_agg(id ORDER BY id), '{}') INTO global_ids FROM public.rubrics WHERE owner_tenant_id IS NULL;
    -- Registered tenants: the GLOBAL_SHARED registries and the tenant that Alembic binds on an isolated data plane
    -- (migration_tenant_id). job_dispatch_summary keeps a row for each tenant that ever had a job.
    FOR tenant IN SELECT id FROM public.organizations UNION SELECT tenant_id FROM public.tenant_public_profiles
            UNION SELECT tenant_id FROM public.job_dispatch_summary UNION SELECT bound FROM (
            SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '') AS bound) AS b
            WHERE bound IS NOT NULL ORDER BY 1 LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        -- Snapshots, memory metadata and bundles are matched as text: a json reader fails on a \u0000 escape.
        FOR ref IN SELECT g.id,
                (SELECT string_agg(f.id || ' ' || f.status || '/' || COALESCE(f.template_lifecycle_status, '-'), ', ' ORDER BY f.id)
                    FROM public.task_families AS f WHERE f.tenant_id = tenant AND (f.rubric_id = g.id OR EXISTS (
                        SELECT 1 FROM json_array_elements(CASE WHEN json_typeof(f.flow_config->'attempts') = 'array'
                            THEN f.flow_config->'attempts' ELSE '[]'::json END) AS a
                        WHERE a->>'rubric_id' = g.id))) AS families,
                (SELECT count(*) FROM public.sessions AS s WHERE s.tenant_id = tenant
                    AND strpos(CAST(s.instrument_snapshot AS text), g.id) > 0) AS sessions,
                (SELECT count(*) FROM public.score_runs AS r WHERE r.tenant_id = tenant AND r.rubric_record_id = g.id) AS score_runs,
                (SELECT count(*) FROM public.memory_entries AS m WHERE m.tenant_id = tenant
                    AND (m.source_entity_id = g.id OR strpos(CAST(m.metadata_json AS text), g.id) > 0)) AS memory_entries,
                (SELECT count(*) FROM public.memory_chunks AS c WHERE c.tenant_id = tenant
                    AND strpos(CAST(c.metadata_json AS text), g.id) > 0) AS memory_chunks,
                (SELECT count(*) FROM public.scenario_revisions AS v WHERE v.tenant_id = tenant
                    AND strpos(v.bundle, g.id) > 0) AS scenario_revisions,
                -- A generation job loads attempts[].rubric_id from its request when it runs (generate_job_materials).
                jobs.open, jobs.closed
            FROM unnest(global_ids) AS g(id) CROSS JOIN LATERAL (
                SELECT count(*) FILTER (WHERE j.status IN ('pending', 'running', 'retrying')) AS open,
                    count(*) FILTER (WHERE j.status NOT IN ('pending', 'running', 'retrying')) AS closed
                FROM public.job_runs AS j WHERE j.tenant_id = tenant AND strpos(CAST(j.request_payload AS text)
                    || COALESCE(CAST(j.result_payload AS text), ''), g.id) > 0) AS jobs ORDER BY g.id LOOP
            CONTINUE WHEN ref.families IS NULL AND ref.sessions + ref.score_runs + ref.memory_entries
                + ref.memory_chunks + ref.scenario_revisions + ref.open + ref.closed = 0;
            ref_rubric := ref_rubric || ref.id;
            ref_family := ref_family || (ref.families IS NOT NULL);
            ref_line := ref_line || ('rubric-global-read:   tenant ' || tenant || ': families '
                || COALESCE(ref.families, 'none') || '; sessions ' || ref.sessions || '; score_runs ' || ref.score_runs
                || '; memory_entries ' || ref.memory_entries || '; memory_chunks ' || ref.memory_chunks
                || '; scenario_revisions ' || ref.scenario_revisions || '; jobs open ' || ref.open
                || '; jobs closed ' || ref.closed);
        END LOOP;
    END LOOP;
    PERFORM set_config('app.current_tenant_id', 'rubric-global-read', true);
    FOR rubric IN SELECT r.id, r.version,
            (SELECT count(*) FROM public.analytics_score_completions AS c WHERE c.rubric_record_id = r.id) AS analytics
            FROM public.rubrics AS r WHERE r.id = ANY(global_ids) ORDER BY r.id LOOP
        RAISE NOTICE USING MESSAGE = 'rubric-global-read: rubric ' || rubric.id || ' version ' || rubric.version
            || '; analytics_score_completions ' || rubric.analytics;
        FOR i IN 1..cardinality(ref_rubric) LOOP
            IF ref_rubric[i] = rubric.id THEN
                RAISE NOTICE USING MESSAGE = ref_line[i];
            END IF;
        END LOOP;
        SELECT count(*) FILTER (WHERE f), count(*) INTO family_tenants, any_tenants
            FROM unnest(ref_rubric, ref_family) AS u(r, f) WHERE r = rubric.id;
        -- Index 1 counts rubrics with no tenant, 2 with one tenant, 3 with several.
        by_family[least(family_tenants, 2) + 1] := by_family[least(family_tenants, 2) + 1] + 1;
        by_any[least(any_tenants, 2) + 1] := by_any[least(any_tenants, 2) + 1] + 1;
    END LOOP;
    RAISE NOTICE USING MESSAGE = 'rubric-global-read: ' || cardinality(global_ids) || ' global rubrics; by family: '
        || by_family[2] || ' one tenant, ' || by_family[3] || ' several, ' || by_family[1] || ' none; by any reference: '
        || by_any[2] || ' one tenant, ' || by_any[3] || ' several, ' || by_any[1] || ' none'
        || '; registered tenants only; the backfill counts families in every tenant';
END $$;
ROLLBACK;
