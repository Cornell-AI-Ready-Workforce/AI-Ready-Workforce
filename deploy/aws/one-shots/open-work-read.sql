-- A nonzero migrations task exit blocks every scale-rest service update.
BEGIN;
SET TRANSACTION ISOLATION LEVEL REPEATABLE READ;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL row_security = on;

DO $$
DECLARE
    tenant text;
    cutoff timestamptz := now() - interval '30 minutes';
    checked_tenants text[] := '{}';
    jobs bigint := 0;
    sessions_checked bigint := 0;
    outstanding bigint := 0;
    recent bigint := 0;
    coverage record;
BEGIN
    FOR tenant IN
        SELECT id FROM public.organizations
        UNION SELECT tenant_id FROM public.tenant_public_profiles
        UNION SELECT tenant_id FROM public.job_dispatch_summary
        UNION SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '')
            WHERE NULLIF(current_setting('aiw.migration_tenant_id', true), '') IS NOT NULL
    LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        checked_tenants := array_append(checked_tenants, tenant);
        SELECT jobs + count(*), outstanding + count(*) FILTER (
            WHERE job_type NOT IN ('assessment_autorevoke', 'session_timebox_sweep')
              AND status IN ('pending', 'retrying', 'running'))
        INTO jobs, outstanding FROM public.job_runs WHERE tenant_id = tenant;
        SELECT sessions_checked + count(*), recent + count(*) FILTER (
            WHERE created_at >= cutoff OR updated_at >= cutoff)
        INTO sessions_checked, recent FROM public.sessions WHERE tenant_id = tenant;
        IF EXISTS (
            SELECT FROM public.event_logs WHERE tenant_id = tenant AND created_at >= cutoff
        ) OR EXISTS (
            SELECT FROM public.score_runs WHERE tenant_id = tenant AND created_at >= cutoff
        ) OR EXISTS (
            SELECT FROM public.candidate_workspace_messages WHERE tenant_id = tenant AND created_at >= cutoff
        ) OR EXISTS (
            SELECT FROM public.candidate_workspace_artifact_revisions WHERE tenant_id = tenant AND created_at >= cutoff
        ) OR EXISTS (
            SELECT FROM public.candidate_workspace_tool_invocations WHERE tenant_id = tenant AND updated_at >= cutoff
        ) THEN
            recent := recent + 1;
        END IF;
    END LOOP;
    RAISE NOTICE 'open-work: tenants checked=%', cardinality(checked_tenants);
    FOR coverage IN
        SELECT source, counted,
               CASE WHEN reltuples < 0 THEN 'unknown' ELSE round(reltuples)::bigint::text END AS estimate
        FROM (VALUES ('sessions', sessions_checked), ('job_runs', jobs)) AS totals(source, counted)
        LEFT JOIN pg_catalog.pg_class ON oid = to_regclass('public.' || source)
    LOOP
        RAISE NOTICE 'open-work: coverage table=% counted=% estimate=%',
            coverage.source, coverage.counted, COALESCE(coverage.estimate, 'unknown');
    END LOOP;
    IF outstanding > 0 THEN
        RAISE EXCEPTION 'open-work: jobs outstanding';
    END IF;
    IF recent > 0 THEN
        RAISE EXCEPTION 'open-work: session activity within 30 minutes';
    END IF;
    -- A SELECT under forced RLS cannot see a missing tenant. PostgreSQL validates
    -- a CHECK against every row. Take the exclusive lock last and roll it back.
    PERFORM set_config('aiw.checked_tenants', checked_tenants::text, true);
    BEGIN
        ALTER TABLE public.sessions ADD CONSTRAINT open_work_session_coverage
            CHECK ((tenant_id = ANY (current_setting('aiw.checked_tenants')::text[])) IS TRUE);
    EXCEPTION WHEN check_violation THEN
        RAISE EXCEPTION 'open-work: incomplete session coverage in tenant registry';
    END;
END $$;
ROLLBACK;
