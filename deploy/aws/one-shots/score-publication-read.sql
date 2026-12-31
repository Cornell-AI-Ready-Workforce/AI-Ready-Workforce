-- Score publication read: read only, ends in ROLLBACK. Counts the sessions whose report belongs to a completed current
-- score run while no feedback_instance_served event exists (a score available, its feedback unpublished), and the
-- failed_permanent score jobs. The owner decides from these counts whether the publication repair is built.
-- Accepts 20261111_0001_judge_checkpoints,
-- 20261115_0001_score_promotions,
-- 20261113_0001_call_metrics, or 20261202_0001_query_indexes and the job constraint and dispatch revisions.
-- NOTICE lines hold counts and SQL literals only: the bucket names below, a CASE literal for each declared session and
-- job status, and other for any status outside them. No id, no row content, no stored value.
-- Tenant tables are read tenant by tenant under forced row level security, as lifecycle-census-read.sql reads; it does
-- not lift FORCE ROW LEVEL SECURITY, so it sees registered tenants only.
-- Buckets, first match: other_protocol is a score result whose scoring_protocol is not steps_v1 (the serve refuses
-- it); unread is a session whose stored policy text holds a \u0000 escape, which is not parsed; not_required is a
-- transfer study exit or a self_reflection session on Task 1 (no non-preview participant row with
-- attempt_index 2); preview is a staff family preview (a preview participant row or sessions.is_preview); required is
-- every other session, open-entry tryout sessions included.
-- The job is the score job of the current run (score_runs.job_id), which a requeue would run again.
-- Indexes per tenant: the run note holds the plan at production size.
-- Any database error becomes one fixed line with its SQLSTATE. Runbook: score-publication-read.md.
BEGIN;
SET TRANSACTION READ ONLY;
-- Read only: it takes ACCESS SHARE locks only. It gives up instead of queueing behind a schema lock.
SET LOCAL statement_timeout = '300s';
SET LOCAL lock_timeout = '5s';

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN (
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
        RAISE EXCEPTION USING ERRCODE = 'SPR01', MESSAGE = 'alembic_version was not one of '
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
    -- The main block below repeats these branches: a DO block cannot share a handler.
    WHEN SQLSTATE 'SPR01' THEN
        RAISE;
    WHEN lock_not_available THEN
        RAISE EXCEPTION USING ERRCODE = '55P03', MESSAGE = 'score-publication-read: failed: SQLSTATE 55P03 lock_not_available; nothing read';
    WHEN query_canceled THEN
        RAISE EXCEPTION USING ERRCODE = '57014', MESSAGE = 'score-publication-read: failed: SQLSTATE 57014 query_canceled; nothing read';
    WHEN deadlock_detected THEN
        RAISE EXCEPTION USING ERRCODE = '40P01', MESSAGE = 'score-publication-read: failed: SQLSTATE 40P01 deadlock_detected; nothing read';
    WHEN OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'score-publication-read: failed: SQLSTATE ' || SQLSTATE
            || ' other; nothing read';
END $$;

DO $$
DECLARE
    tenant text;
    tenants integer := 0;
    nul text := E'\\u0000';
    found_bucket text[] := '{}';
    found_status text[] := '{}';
    found_job text[] := '{}';
    found_count bigint[] := '{}';
    found_held bigint[] := '{}';
    found_any bigint[] := '{}';
    failed_jobs bigint := 0;
    item record;
    totals record;
BEGIN
    -- Registered tenants, as in lifecycle-census-read.sql, and the tenant that Alembic binds on an isolated data plane.
    FOR tenant IN SELECT id FROM public.organizations UNION SELECT tenant_id FROM public.tenant_public_profiles
            UNION SELECT tenant_id FROM public.job_dispatch_summary UNION SELECT bound FROM (
            SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '') AS bound) AS b
            WHERE bound IS NOT NULL ORDER BY 1 LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        tenants := tenants + 1;
        FOR item IN SELECT CASE WHEN x.scoring_protocol IS DISTINCT FROM 'steps_v1' THEN 'other_protocol'
                    WHEN x.unread THEN 'unread'
                    WHEN x.study_exit THEN 'not_required'
                    WHEN x.feedback_condition = 'self_reflection' AND NOT x.task2 THEN 'not_required'
                    WHEN x.preview THEN 'preview'
                    ELSE 'required' END AS bucket,
                -- The declared statuses, as lifecycle-census-read.sql declares them, each as a literal.
                CASE x.status WHEN 'active' THEN 'active' WHEN 'scored' THEN 'scored' WHEN 'submitted' THEN 'submitted'
                    WHEN 'void' THEN 'void' ELSE 'other' END AS status,
                CASE WHEN x.job_id IS NULL THEN 'none' ELSE CASE x.job_status WHEN 'completed' THEN 'completed'
                    WHEN 'failed_permanent' THEN 'failed_permanent' WHEN 'pending' THEN 'pending'
                    WHEN 'retrying' THEN 'retrying' WHEN 'running' THEN 'running' ELSE 'other' END END AS job_status,
                count(*) AS n, count(*) FILTER (WHERE x.held) AS held, count(*) FILTER (WHERE x.held_any) AS held_any
            FROM (SELECT s.status, res.scoring_protocol, strpos(s.policy::text, nul) > 0 AS unread,
                    CASE WHEN strpos(s.policy::text, nul) = 0 THEN s.policy ->> 'study_exit' = 'true' END AS study_exit,
                    CASE WHEN strpos(s.policy::text, nul) = 0 THEN s.policy ->> 'feedback_condition' END
                        AS feedback_condition,
                    -- The Task index of steps_records._packet_inputs: preview and single sessions are Task 1.
                    EXISTS (SELECT 1 FROM public.assessment_participants AS p WHERE p.tenant_id = tenant
                        AND p.session_id = s.id AND NOT p.is_preview AND p.attempt_index = 2) AS task2,
                    -- A preview on either row, as session_timebox_sweep reads it.
                    s.is_preview OR EXISTS (SELECT 1 FROM public.assessment_participants AS p
                        WHERE p.tenant_id = tenant AND p.session_id = s.id AND p.is_preview) AS preview,
                    run.job_id, j.status AS job_status,
                    -- The job of the current run, which a requeue would run again.
                    EXISTS (SELECT 1 FROM public.steps_judge_checkpoints AS c WHERE c.tenant_id = tenant
                        AND c.job_id = run.job_id) AS held,
                    EXISTS (SELECT 1 FROM public.job_runs AS jr JOIN public.steps_judge_checkpoints AS c
                        ON c.tenant_id = tenant AND c.job_id = jr.id WHERE jr.tenant_id = tenant
                        AND jr.target_type = 'session' AND jr.target_id = r.session_id AND jr.job_type = 'score')
                        AS held_any
                FROM public.reports AS r
                JOIN public.score_results AS res ON res.tenant_id = tenant AND res.id = r.score_result_id
                JOIN public.score_runs AS run ON run.tenant_id = tenant AND run.id = res.score_run_id
                    AND run.is_current AND run.status = 'completed'
                JOIN public.sessions AS s ON s.tenant_id = tenant AND s.id = r.session_id
                LEFT JOIN public.job_runs AS j ON j.tenant_id = tenant AND j.id = run.job_id
                WHERE r.tenant_id = tenant AND NOT EXISTS (SELECT 1 FROM public.event_logs AS e
                    WHERE e.tenant_id = tenant AND e.session_id = r.session_id
                    AND e.event_type = 'feedback_instance_served')) AS x
            GROUP BY 1, 2, 3 LOOP
            found_bucket := found_bucket || item.bucket;
            found_status := found_status || item.status;
            found_job := found_job || item.job_status;
            found_count := found_count || item.n;
            found_held := found_held || item.held;
            found_any := found_any || item.held_any;
        END LOOP;
        failed_jobs := failed_jobs + (SELECT count(*) FROM public.job_runs
            WHERE tenant_id = tenant AND job_type = 'score' AND status = 'failed_permanent');
    END LOOP;

    SELECT COALESCE(sum(n), 0) AS total,
            COALESCE(sum(n) FILTER (WHERE bucket = 'required'), 0) AS required,
            COALESCE(sum(n) FILTER (WHERE bucket = 'not_required'), 0) AS not_required,
            COALESCE(sum(n) FILTER (WHERE bucket = 'preview'), 0) AS preview,
            COALESCE(sum(n) FILTER (WHERE bucket = 'unread'), 0) AS unread,
            COALESCE(sum(n) FILTER (WHERE bucket = 'other_protocol'), 0) AS other_protocol,
            COALESCE(sum(held) FILTER (WHERE bucket = 'required'), 0) AS held,
            COALESCE(sum(held_any) FILTER (WHERE bucket = 'required'), 0) AS held_any
        INTO totals FROM unnest(found_bucket, found_count, found_held, found_any) AS u(bucket, n, held, held_any);
    RAISE NOTICE USING MESSAGE = 'score-publication-read: report on a completed current run, no served feedback '
        || totals.total || '; required ' || totals.required || ', not_required ' || totals.not_required
        || ', preview ' || totals.preview || ', unread ' || totals.unread || ', other_protocol ' || totals.other_protocol;
    FOR item IN SELECT bucket, status, job_status, sum(n) AS n, sum(held) AS held
            FROM unnest(found_bucket, found_status, found_job, found_count, found_held) AS u(bucket, status, job_status,
                n, held)
            GROUP BY 1, 2, 3 ORDER BY bucket COLLATE "C", status COLLATE "C", job_status COLLATE "C" LOOP
        RAISE NOTICE USING MESSAGE = 'score-publication-read:   ' || item.bucket || ', session ' || item.status
            || ', current run score job ' || item.job_status || ': ' || item.n || '; judge checkpoints held '
            || item.held;
    END LOOP;
    RAISE NOTICE USING MESSAGE = 'score-publication-read: required with judge checkpoints held by the current run '
        || 'score job ' || totals.held || '; under any score job ' || totals.held_any;
    RAISE NOTICE USING MESSAGE = 'score-publication-read: score jobs failed_permanent ' || failed_jobs;
    RAISE NOTICE USING MESSAGE = 'score-publication-read: ' || tenants || ' registered tenants; registered tenants only';
EXCEPTION
    -- Any error becomes a fixed line: its message, DETAIL and CONTEXT can quote row locations, statement text or row
    -- values. query_canceled is named because OTHERS does not catch it.
    WHEN lock_not_available THEN
        RAISE EXCEPTION USING ERRCODE = '55P03', MESSAGE = 'score-publication-read: failed: SQLSTATE 55P03 lock_not_available; nothing read';
    WHEN query_canceled THEN
        RAISE EXCEPTION USING ERRCODE = '57014', MESSAGE = 'score-publication-read: failed: SQLSTATE 57014 query_canceled; nothing read';
    WHEN deadlock_detected THEN
        RAISE EXCEPTION USING ERRCODE = '40P01', MESSAGE = 'score-publication-read: failed: SQLSTATE 40P01 deadlock_detected; nothing read';
    WHEN OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'score-publication-read: failed: SQLSTATE ' || SQLSTATE
            || ' other; nothing read';
END $$;
ROLLBACK;
