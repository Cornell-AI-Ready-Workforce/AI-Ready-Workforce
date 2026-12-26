-- Orphan job attempts: closes each job_attempts row that is still running while its job_runs row is completed or
-- failed_permanent. It writes the status and error code that a claim writes to an earlier attempt that lost its lease
-- (interrupt_lost_attempts in services/job_lifecycle.py): status interrupted, error_code lease_expired. completed_at is
-- now(), the repair time, not the reclaim time: one shared timestamp marks the repaired rows. It changes no job_runs
-- row and no attempt of a pending, running or retrying job. Claims before attempt fencing left a superseded
-- attempt running; nothing closed it once the later attempt ended the job. A second run changes nothing.
-- Accepts 20261110_0003_assignment_modes,
-- 20261111_0001_judge_checkpoints,
-- 20261115_0001_score_promotions,
-- 20261113_0001_call_metrics, or 20261202_0001_query_indexes and the job constraint and dispatch revisions.
-- Keeps alembic_version. Tenant by tenant under forced row level security, as lifecycle-census-read.sql reads; it does
-- not lift FORCE ROW LEVEL SECURITY. Limit: a tenant that no source below names is not reached and not counted.
-- job_dispatch_summary holds a row for each tenant that ever inserted a job.
-- Locks: FOR SHARE on the terminal jobs that hold a running attempt, and the updated attempt rows, until COMMIT. Only
-- attempts of the jobs that the lock statement locked change; a job that ends after that statement waits for a second
-- run. Claims select only pending, retrying and lease-expired running jobs, so no claim waits. A re-pend of a locked job
-- (timebox sweep reuse, operator requeue) waits for the commit.
-- Refuses, and changes nothing, when a running attempt belongs to a job whose status is outside the five that
-- services/jobs.py writes, or when a count does not reconcile. NOTICE lines hold counts only; any other database error
-- becomes one fixed line with its SQLSTATE. Runbook: orphan-job-attempts.md.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN (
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
        RAISE EXCEPTION USING ERRCODE = 'OJA01', MESSAGE = 'alembic_version was not one of '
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
EXCEPTION
    -- The same handler as the main block below: a DO block cannot share one.
    WHEN SQLSTATE 'OJA01' THEN
        RAISE;
    WHEN lock_not_available THEN
        RAISE EXCEPTION USING ERRCODE = '55P03', MESSAGE = 'orphan-job-attempts: failed: SQLSTATE 55P03 lock_not_available; nothing changed';
    WHEN query_canceled THEN
        RAISE EXCEPTION USING ERRCODE = '57014', MESSAGE = 'orphan-job-attempts: failed: SQLSTATE 57014 query_canceled; nothing changed';
    WHEN deadlock_detected THEN
        RAISE EXCEPTION USING ERRCODE = '40P01', MESSAGE = 'orphan-job-attempts: failed: SQLSTATE 40P01 deadlock_detected; nothing changed';
    WHEN OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'orphan-job-attempts: failed: SQLSTATE ' || SQLSTATE
            || ' other; nothing changed';
END $$;

DO $$
DECLARE
    -- JobRunStatus in models/jobs.py; the first two are terminal.
    statuses text[] := ARRAY['completed', 'failed_permanent', 'pending', 'retrying', 'running'];
    before_n bigint[] := ARRAY[0, 0, 0, 0, 0];
    other bigint := 0;
    locked bigint := 0;
    locked_ids text[];
    target bigint := 0;
    on_completed bigint := 0;
    on_failed bigint := 0;
    superseded bigint := 0;
    left_over bigint := 0;
    after_n bigint := 0;
    tenants integer := 0;
    tenant text;
    previous_tenant text := current_setting('app.current_tenant_id', true);
    item record;
    changed record;
    counts text;
BEGIN
    -- Registered tenants, as in lifecycle-census-read.sql, and the tenant that Alembic binds on an isolated data plane.
    FOR tenant IN SELECT id FROM public.organizations UNION SELECT tenant_id FROM public.tenant_public_profiles
            UNION SELECT tenant_id FROM public.job_dispatch_summary UNION SELECT bound FROM (
            SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '') AS bound) AS b
            WHERE bound IS NOT NULL ORDER BY 1 LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        tenants := tenants + 1;
        -- A locked job cannot leave its terminal status until COMMIT. Later statements touch only these jobs.
        SELECT COALESCE(array_agg(l.id), '{}') INTO locked_ids FROM (SELECT j.id FROM public.job_runs AS j
            WHERE j.tenant_id = tenant AND j.status IN ('completed', 'failed_permanent')
            AND EXISTS (SELECT 1 FROM public.job_attempts AS a WHERE a.tenant_id = tenant AND a.job_id = j.id
                AND a.status = 'running') FOR SHARE OF j) AS l;
        locked := locked + cardinality(locked_ids);
        FOR item IN SELECT j.status, count(*) AS n FROM public.job_attempts AS a JOIN public.job_runs AS j
                ON j.tenant_id = a.tenant_id AND j.id = a.job_id
                WHERE a.tenant_id = tenant AND a.status = 'running' GROUP BY j.status LOOP
            IF item.status = ANY(statuses) THEN
                before_n[array_position(statuses, item.status)] := before_n[array_position(statuses, item.status)] + item.n;
            ELSE
                other := other + item.n;
            END IF;
        END LOOP;
        target := target + (SELECT count(*) FROM public.job_attempts AS a
            WHERE a.tenant_id = tenant AND a.job_id = ANY(locked_ids) AND a.status = 'running');
        WITH closed AS (
            UPDATE public.job_attempts AS a SET status = 'interrupted', error_code = 'lease_expired', completed_at = now()
              FROM public.job_runs AS j
             WHERE a.tenant_id = tenant AND a.job_id = ANY(locked_ids) AND j.tenant_id = tenant AND j.id = a.job_id
               AND a.status = 'running' AND j.status IN ('completed', 'failed_permanent')
            RETURNING j.status AS job_status, a.attempt_no < j.attempt_count AS below
        )
        SELECT count(*) FILTER (WHERE job_status = 'completed') AS on_completed,
               count(*) FILTER (WHERE job_status = 'failed_permanent') AS on_failed,
               count(*) FILTER (WHERE below) AS below INTO changed FROM closed;
        on_completed := on_completed + changed.on_completed;
        on_failed := on_failed + changed.on_failed;
        superseded := superseded + changed.below;
        left_over := left_over + (SELECT count(*) FROM public.job_attempts AS a
            WHERE a.tenant_id = tenant AND a.job_id = ANY(locked_ids) AND a.status = 'running');
        -- The verification count covers every terminal job of the tenant, locked or not.
        after_n := after_n + (SELECT count(*) FROM public.job_attempts AS a JOIN public.job_runs AS j
            ON j.tenant_id = a.tenant_id AND j.id = a.job_id
            WHERE a.tenant_id = tenant AND a.status = 'running' AND j.status IN ('completed', 'failed_permanent'));
    END LOOP;
    PERFORM set_config('app.current_tenant_id', COALESCE(previous_tenant, ''), true);

    SELECT string_agg(s || ' ' || n, ', ') INTO counts FROM unnest(statuses, before_n) AS u(s, n);
    RAISE NOTICE USING MESSAGE = 'orphan-job-attempts: before: running attempts by job status: ' || counts
        || '; other ' || other;
    IF other > 0 THEN
        RAISE EXCEPTION USING ERRCODE = 'OJA01', MESSAGE = 'orphan-job-attempts: ' || other || ' running attempts '
            || 'belong to jobs with a status outside ' || array_to_string(statuses, ', ') || '; nothing changed';
    END IF;
    IF on_completed + on_failed <> target OR left_over <> 0 THEN
        RAISE EXCEPTION USING ERRCODE = 'OJA01', MESSAGE = 'orphan-job-attempts: closed ' || (on_completed + on_failed)
            || ' of ' || target || '; ' || left_over || ' still running on locked jobs; nothing changed';
    END IF;
    RAISE NOTICE USING MESSAGE = 'orphan-job-attempts: running -> interrupted (error_code lease_expired): '
        || (on_completed + on_failed) || ' attempts on ' || locked || ' jobs; job completed ' || on_completed
        || ', job failed_permanent ' || on_failed || '; below the job attempt_count ' || superseded || ', at or above it '
        || (on_completed + on_failed - superseded);
    RAISE NOTICE USING MESSAGE = 'orphan-job-attempts: after: running attempts on completed or failed_permanent jobs '
        || after_n || ' in the ' || tenants || ' registered tenants'
        || CASE WHEN on_completed + on_failed = 0 THEN '; nothing to change' ELSE '' END;
EXCEPTION
    -- The refusals above pass unchanged. Any other error becomes a fixed line: its message, DETAIL and CONTEXT can quote
    -- row locations, statement text or row values. query_canceled is named because OTHERS does not catch it.
    WHEN SQLSTATE 'OJA01' THEN
        RAISE;
    WHEN lock_not_available THEN
        RAISE EXCEPTION USING ERRCODE = '55P03', MESSAGE = 'orphan-job-attempts: failed: SQLSTATE 55P03 lock_not_available; nothing changed';
    WHEN query_canceled THEN
        RAISE EXCEPTION USING ERRCODE = '57014', MESSAGE = 'orphan-job-attempts: failed: SQLSTATE 57014 query_canceled; nothing changed';
    WHEN deadlock_detected THEN
        RAISE EXCEPTION USING ERRCODE = '40P01', MESSAGE = 'orphan-job-attempts: failed: SQLSTATE 40P01 deadlock_detected; nothing changed';
    WHEN OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'orphan-job-attempts: failed: SQLSTATE ' || SQLSTATE
            || ' other; nothing changed';
END $$;
COMMIT;
