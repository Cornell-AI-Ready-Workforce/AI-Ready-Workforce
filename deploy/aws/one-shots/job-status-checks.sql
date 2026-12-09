-- Refuse legacy statuses before installing any check. Each ALTER commits separately.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL row_security = on;

DO $$
DECLARE
    tenant text;
    bad_sessions bigint := 0;
    bad_job_runs bigint := 0;
    bad_job_attempts bigint := 0;
BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN ('20261202_0001_query_indexes')) <> 1
            FROM public.alembic_version) THEN
        RAISE EXCEPTION 'job-status-checks: unexpected database revision';
    END IF;
    FOR tenant IN
        SELECT id FROM public.organizations
        UNION SELECT tenant_id FROM public.tenant_public_profiles
        UNION SELECT tenant_id FROM public.job_dispatch_summary
        UNION SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '')
            WHERE NULLIF(current_setting('aiw.migration_tenant_id', true), '') IS NOT NULL
    LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        bad_sessions := bad_sessions + (SELECT count(*) FROM public.sessions
            WHERE tenant_id = tenant AND status NOT IN ('active', 'ready', 'in_progress', 'submitted', 'scored', 'void', 'completed'));
        bad_job_runs := bad_job_runs + (SELECT count(*) FROM public.job_runs
            WHERE tenant_id = tenant AND status NOT IN ('pending', 'running', 'retrying', 'completed', 'failed_permanent'));
        bad_job_attempts := bad_job_attempts + (SELECT count(*) FROM public.job_attempts
            WHERE tenant_id = tenant AND status NOT IN ('running', 'completed', 'failed', 'interrupted'));
    END LOOP;
    IF bad_sessions + bad_job_runs + bad_job_attempts > 0 THEN
        RAISE EXCEPTION 'job-status-checks: invalid statuses sessions %, job_runs %, job_attempts %',
            bad_sessions, bad_job_runs, bad_job_attempts USING ERRCODE = 'JSC01';
    END IF;
EXCEPTION
    WHEN SQLSTATE 'JSC01' THEN RAISE;
    WHEN query_canceled OR OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'job-status-checks: failed SQLSTATE ' || SQLSTATE;
END $$;
COMMIT;

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '5s';

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN ('20261202_0001_query_indexes')) <> 1
            FROM public.alembic_version) THEN
        RAISE EXCEPTION 'job-status-checks: unexpected database revision';
    END IF;
END $$;

ALTER TABLE public.sessions ADD CONSTRAINT ck_sessions_status
    CHECK (status IN ('active', 'ready', 'in_progress', 'submitted', 'scored', 'void', 'completed')) NOT VALID;
COMMIT;

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '5s';

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN ('20261202_0001_query_indexes')) <> 1
            FROM public.alembic_version) THEN
        RAISE EXCEPTION 'job-status-checks: unexpected database revision';
    END IF;
END $$;

ALTER TABLE public.job_runs ADD CONSTRAINT ck_job_runs_status
    CHECK (status IN ('pending', 'running', 'retrying', 'completed', 'failed_permanent')) NOT VALID;
COMMIT;

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '5s';

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN ('20261202_0001_query_indexes')) <> 1
            FROM public.alembic_version) THEN
        RAISE EXCEPTION 'job-status-checks: unexpected database revision';
    END IF;
END $$;

ALTER TABLE public.job_attempts ADD CONSTRAINT ck_job_attempts_status
    CHECK (status IN ('running', 'completed', 'failed', 'interrupted')) NOT VALID;
COMMIT;
