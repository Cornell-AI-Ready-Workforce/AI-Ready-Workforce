-- Library organization read: counts only, under forced row level security. No row content reaches NOTICE.
-- Accepts 20261111_0001_judge_checkpoints,
-- 20261115_0001_score_promotions,
-- 20261113_0001_call_metrics, or 20261202_0001_query_indexes and the job constraint and dispatch revisions.
-- A session is a preview if its own marker or a linked participant marker is set.
-- Between-task Task 1 requires attempt_index = 1 and has role baseline_evidence in the platform. A single-attempt
-- participant has index NULL and role single and is never between tasks. assessment_runs_attempts.py creates Task 2
-- only for baseline_evidence participants, with attempt_index 2 and source_session_id pointing to Task 1.
-- assessment_runs.py launch copies the index and source into session policy and links that session to the participant.
-- Read the participant columns; no policy JSON is parsed.
-- A linked non-preview Task 2 session, in any status, ends the between-task interval for its source session.
-- A Task 2 participant with no session is an unlaunched link and leaves Task 1 between tasks. Group ids do not link
-- the sessions: the launch code can give Task 2 a new group when Task 1 has none.
-- D24: Task 1 status scored goes in between_tasks_scored. Every other non-void status goes in between_tasks_open.
-- A row scored only through a timestamp or score record, with another non-void status, lands in between_tasks_open,
-- not between_tasks_scored. A void Task 1 is excluded from both counts.
BEGIN;
SET TRANSACTION READ ONLY;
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
        RAISE EXCEPTION USING ERRCODE = 'LOR01', MESSAGE = 'alembic_version was not one of '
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
    WHEN SQLSTATE 'LOR01' THEN
        RAISE;
    WHEN lock_not_available THEN
        RAISE EXCEPTION USING ERRCODE = '55P03', MESSAGE = 'library-org-read: failed: SQLSTATE 55P03 lock_not_available; nothing read';
    WHEN query_canceled THEN
        RAISE EXCEPTION USING ERRCODE = '57014', MESSAGE = 'library-org-read: failed: SQLSTATE 57014 query_canceled; nothing read';
    WHEN deadlock_detected THEN
        RAISE EXCEPTION USING ERRCODE = '40P01', MESSAGE = 'library-org-read: failed: SQLSTATE 40P01 deadlock_detected; nothing read';
    WHEN OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'library-org-read: failed: SQLSTATE ' || SQLSTATE
            || ' other; nothing read';
END $$;

DO $$
DECLARE
    tenant text;
    library_organizations integer := 0;
    runs bigint := 0;
    participants bigint := 0;
    active_sessions bigint := 0;
    scored_sessions bigint := 0;
    submitted_sessions bigint := 0;
    void_sessions bigint := 0;
    other_sessions bigint := 0;
    between_scored bigint := 0;
    between_open bigint := 0;
BEGIN
    -- The unique library flag selects the tenant. Bind it as score-publication-read.sql does; do not lift RLS.
    FOR tenant IN SELECT id FROM public.organizations WHERE is_scenario_library ORDER BY id LOOP
        library_organizations := library_organizations + 1;
        PERFORM set_config('app.current_tenant_id', tenant, true);
        SELECT count(*) INTO runs FROM public.assessment_runs WHERE tenant_id = tenant;
        SELECT count(*) INTO participants FROM public.assessment_participants
            WHERE tenant_id = tenant AND NOT is_preview;
        SELECT count(*) FILTER (WHERE x.status = 'active'), count(*) FILTER (WHERE x.status = 'scored'),
                count(*) FILTER (WHERE x.status = 'submitted'), count(*) FILTER (WHERE x.status = 'void'),
                count(*) FILTER (WHERE x.status = 'other')
            INTO active_sessions, scored_sessions, submitted_sessions, void_sessions, other_sessions
            FROM (SELECT CASE s.status WHEN 'active' THEN 'active' WHEN 'scored' THEN 'scored'
                    WHEN 'submitted' THEN 'submitted' WHEN 'void' THEN 'void' ELSE 'other' END AS status
                FROM public.sessions AS s WHERE s.tenant_id = tenant AND NOT s.is_preview
                    AND NOT EXISTS (SELECT 1 FROM public.assessment_participants AS p
                        WHERE p.tenant_id = tenant AND p.session_id = s.id AND p.is_preview)) AS x;
        SELECT count(*) FILTER (WHERE s.status = 'scored'), count(*) FILTER (WHERE s.status <> 'scored')
            INTO between_scored, between_open
            FROM public.assessment_participants AS p
            JOIN public.sessions AS s ON s.tenant_id = tenant AND s.id = p.session_id
            WHERE p.tenant_id = tenant AND NOT p.is_preview AND NOT s.is_preview
                AND p.attempt_index = 1 AND s.status <> 'void'
                AND NOT EXISTS (SELECT 1 FROM public.assessment_participants AS next_p
                    JOIN public.sessions AS next_s ON next_s.tenant_id = tenant AND next_s.id = next_p.session_id
                    WHERE next_p.tenant_id = tenant AND next_p.attempt_index = 2
                        AND next_p.source_session_id = s.id AND NOT next_p.is_preview AND NOT next_s.is_preview);
    END LOOP;
    RAISE NOTICE 'library-org-read: library organizations %', library_organizations;
    RAISE NOTICE 'library-org-read: assessment runs %', runs;
    RAISE NOTICE 'library-org-read: non-preview participants %', participants;
    RAISE NOTICE 'library-org-read: non-preview sessions active %', active_sessions;
    RAISE NOTICE 'library-org-read: non-preview sessions scored %', scored_sessions;
    RAISE NOTICE 'library-org-read: non-preview sessions submitted %', submitted_sessions;
    RAISE NOTICE 'library-org-read: non-preview sessions void %', void_sessions;
    RAISE NOTICE 'library-org-read: non-preview sessions other %', other_sessions;
    RAISE NOTICE 'library-org-read: between_tasks_scored %', between_scored;
    RAISE NOTICE 'library-org-read: between_tasks_open %', between_open;

EXCEPTION
    -- Any error becomes a fixed line: its message, DETAIL and CONTEXT can quote row locations, statement text or row
    -- values. query_canceled is named because OTHERS does not catch it.
    WHEN lock_not_available THEN
        RAISE EXCEPTION USING ERRCODE = '55P03', MESSAGE = 'library-org-read: failed: SQLSTATE 55P03 lock_not_available; nothing read';
    WHEN query_canceled THEN
        RAISE EXCEPTION USING ERRCODE = '57014', MESSAGE = 'library-org-read: failed: SQLSTATE 57014 query_canceled; nothing read';
    WHEN deadlock_detected THEN
        RAISE EXCEPTION USING ERRCODE = '40P01', MESSAGE = 'library-org-read: failed: SQLSTATE 40P01 deadlock_detected; nothing read';
    WHEN OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'library-org-read: failed: SQLSTATE ' || SQLSTATE
            || ' other; nothing read';
END $$;
ROLLBACK;
