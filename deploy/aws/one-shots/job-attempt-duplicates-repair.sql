-- Draft. Requires the owner's repair decision. See job-attempt-duplicates-repair.md.
BEGIN;
SET TRANSACTION ISOLATION LEVEL REPEATABLE READ;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL row_security = on;

DO $$
DECLARE
    tenant text;
    target record;
    grp record;
    keeper text;
    plan_tenants text[] := '{}';
    plan_jobs text[] := '{}';
    move_ids text[] := '{}';
    base_no integer;
    moved bigint;
    total_groups bigint := 0;
    ineligible bigint := 0;
    ambiguous bigint := 0;
    renumbered bigint := 0;
    raised bigint := 0;
    remaining bigint := 0;
BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN (
            '20261202_0001_query_indexes', '20261209_0001_job_status_checks')) <> 1
            FROM public.alembic_version) THEN
        RAISE EXCEPTION 'unexpected database revision';
    END IF;

    -- Validate every registered tenant before the first write. Lock jobs before attempts, as claims do.
    FOR tenant IN
        SELECT id FROM public.organizations
        UNION SELECT tenant_id FROM public.tenant_public_profiles
        UNION SELECT tenant_id FROM public.job_dispatch_summary
        UNION SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '')
            WHERE NULLIF(current_setting('aiw.migration_tenant_id', true), '') IS NOT NULL
        ORDER BY 1
    LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        FOR target IN
            WITH duplicates AS (
                SELECT job_id, attempt_no FROM public.job_attempts WHERE tenant_id = tenant
                GROUP BY job_id, attempt_no HAVING count(*) > 1
            )
            SELECT j.id, j.status, d.n FROM public.job_runs AS j
            JOIN (SELECT job_id, count(*) AS n FROM duplicates GROUP BY job_id) AS d ON d.job_id = j.id
            WHERE j.tenant_id = tenant ORDER BY j.id FOR UPDATE OF j
        LOOP
            total_groups := total_groups + target.n;
            PERFORM 1 FROM public.job_attempts WHERE tenant_id = tenant AND job_id = target.id FOR UPDATE;
            -- A requeue of a permanently failed job can write back a counter read before this lock.
            IF target.status IS DISTINCT FROM 'completed' OR EXISTS (
                SELECT 1 FROM public.job_attempts
                WHERE tenant_id = tenant AND job_id = target.id AND status = 'running'
            ) THEN
                ineligible := ineligible + target.n;
                CONTINUE;
            END IF;
            plan_tenants := array_append(plan_tenants, tenant);
            plan_jobs := array_append(plan_jobs, target.id::text);
            FOR grp IN
                SELECT array_agg(a.id::text ORDER BY a.started_at, a.id) AS ids, s.created_at,
                    bool_or(a.completed_at IS NULL OR a.completed_at < a.started_at) AS invalid_interval,
                    array_agg(a.id) FILTER (WHERE s.created_at BETWEEN a.started_at AND a.completed_at) AS owners
                FROM public.job_attempts AS a
                LEFT JOIN public.score_runs AS s
                    ON s.tenant_id = a.tenant_id AND s.job_id = a.job_id AND s.job_attempt = a.attempt_no
                WHERE a.tenant_id = tenant AND a.job_id = target.id
                GROUP BY a.attempt_no, s.created_at HAVING count(*) > 1
            LOOP
                -- A run is created inside a claim. Neither the final status nor row order proves ownership.
                IF grp.created_at IS NULL THEN
                    keeper := grp.ids[1];
                ELSIF grp.invalid_interval OR cardinality(grp.owners) IS DISTINCT FROM 1 THEN
                    ambiguous := ambiguous + 1;
                    CONTINUE;
                ELSE
                    keeper := grp.owners[1];
                END IF;
                move_ids := move_ids || array_remove(grp.ids, keeper);
            END LOOP;
        END LOOP;
    END LOOP;
    IF ineligible > 0 OR ambiguous > 0 THEN
        RAISE SQLSTATE 'JAD01';
    END IF;

    FOR target IN
        SELECT * FROM unnest(plan_tenants, plan_jobs) AS plan(scope, id)
    LOOP
        tenant := target.scope;
        PERFORM set_config('app.current_tenant_id', tenant, true);
        -- Reserve even score-only numbers and gaps below a previously raised counter.
        SELECT greatest(j.attempt_count,
            (SELECT max(attempt_no) FROM public.job_attempts WHERE tenant_id = tenant AND job_id = j.id),
            (SELECT max(job_attempt) FROM public.score_runs WHERE tenant_id = tenant AND job_id = j.id))
        INTO base_no FROM public.job_runs AS j WHERE j.tenant_id = tenant AND j.id = target.id;

        WITH moves AS (
            SELECT id, row_number() OVER (ORDER BY started_at, id) AS offset_no
            FROM public.job_attempts WHERE tenant_id = tenant AND job_id = target.id AND id = ANY(move_ids)
        )
        UPDATE public.job_attempts AS a SET attempt_no = base_no + m.offset_no
        FROM moves AS m WHERE a.tenant_id = tenant AND a.job_id = target.id AND a.id = m.id;
        GET DIAGNOSTICS moved = ROW_COUNT;
        renumbered := renumbered + moved;

        UPDATE public.job_runs SET attempt_count = base_no + moved
        WHERE tenant_id = tenant AND id = target.id AND attempt_count < base_no + moved;
        IF FOUND THEN raised := raised + 1; END IF;
        remaining := remaining + (
            SELECT count(*) FROM (
                SELECT attempt_no FROM public.job_attempts WHERE tenant_id = tenant AND job_id = target.id
                GROUP BY attempt_no HAVING count(*) > 1
            ) AS duplicates
        );
    END LOOP;
    IF remaining <> 0 OR renumbered <> cardinality(move_ids) OR raised <> cardinality(plan_jobs) THEN
        RAISE EXCEPTION 'repair count mismatch';
    END IF;

    RAISE NOTICE 'job-attempt-duplicates-repair: groups_repaired %', total_groups;
    RAISE NOTICE 'job-attempt-duplicates-repair: rows_renumbered %', renumbered;
    RAISE NOTICE 'job-attempt-duplicates-repair: jobs_touched %', cardinality(plan_jobs);
    RAISE NOTICE 'job-attempt-duplicates-repair: counters_raised %', raised;
    RAISE NOTICE 'job-attempt-duplicates-repair: groups_left %', remaining;
    RAISE NOTICE 'job-attempt-duplicates-repair: ambiguous_groups %', ambiguous;
EXCEPTION
    WHEN SQLSTATE 'JAD01' THEN
        RAISE EXCEPTION 'job-attempt-duplicates-repair: failed SQLSTATE JAD01 ineligible_groups % ambiguous_groups % groups_left %',
            ineligible, ambiguous, total_groups USING ERRCODE = 'JAD01';
    WHEN query_canceled OR OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'job-attempt-duplicates-repair: failed SQLSTATE ' || SQLSTATE;
END $$;
COMMIT;
