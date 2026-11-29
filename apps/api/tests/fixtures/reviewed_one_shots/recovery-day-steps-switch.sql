-- Switch the two open Recovery Day runs to draft 13 (owner lock L527, owner OK 7 Nov 2026).
-- Family 11111111-1111-4111-8111-111111111111 (tenant org_example-scoring) is the
-- only target. Both open runs launch from it: 33333333 (/tryout open entry) and 22222222
-- (Connect study entry). This sets flow_config.scoring_protocol to steps_v1 and
-- flow_config.scoring_binding to the study1 binding pins. Other flow_config keys, the
-- family columns and the pack text do not change.
-- Launch copies flow_config into the session snapshot, and scoring reads the snapshot, so
-- only sessions launched after the commit score with steps_v1.
-- RUN IT AFTER THE ROLL, not at the usual one-shot stage before roll-api-worker. The
-- release must serve steps_v1 (API, worker and app) and hold the launch fence
-- (app/services/assessment_launch_insert.py). An older API refuses steps_v1 when it reads
-- the family, so every launch of this family would fail.
-- Launch fence: launch and staff session creation insert the session under FOR SHARE on the
-- family row and refuse with launch_family_changed (409, retryable) when the scoring keys
-- changed after their read. So either the insert commits first and guard c counts its
-- session, or it refuses.
-- The pins equal `python -m aiw_scoring.binding_resolution study1` on the release image.
-- test_recovery_day_steps_switch_pins.py fails when they drift from the package files.
-- Run it between Connect batches.
-- Each guard refuses with its letter and a count, and the transaction rolls back:
--   a. the family is on moves_v1;
--   b. both runs are open (not closed) on the family, the rule that launch uses;
--   c. no session of the family, previews aside, is launched, not yet scored or expired
--      (void), and active in the last 24 hours (L542, the guard d window): created,
--      updated, or given a candidate event or a score run in that time. Candidate events,
--      workspace saves and score starts do not move sessions.updated_at. Lab-import score
--      runs do not count. An older open session keeps its frozen snapshot and does not
--      refuse; a NOTICE counts it. The message counts previews;
--   d. no attempt group can still launch Task 2: a baseline_evidence Task 1 whose run has a
--      later attempt, Task 1 submitted or scored, no Task 2 session, Task 1 and Task 2 not
--      revoked, the run not closed, and less than 24 hours (ASSESSMENT_JOURNEY_TTL_HOURS,
--      L310) since Task 1 launched.
-- Post-check, read-only, right after the commit. Use the UTC time of the NOTICE line:
--   BEGIN READ ONLY;
--   SET LOCAL app.current_tenant_id = 'org_example-scoring';
--   SELECT s.id, s.status, s.created_at, CASE
--     WHEN s.is_preview THEN 'allowed: preview'
--     WHEN s.status IN ('scored', 'void') AND s.updated_at < '<switch time UTC>'::timestamptz
--       THEN 'allowed: terminal before the switch'
--     ELSE 'suspected race' END AS class
--   FROM public.sessions s
--   WHERE s.task_family_id = '11111111-1111-4111-8111-111111111111'
--     AND s.created_at >= '<switch time UTC>'::timestamptz - interval '5 minutes'
--     AND s.instrument_snapshot::jsonb #>> '{flow_config,scoring_protocol}' = 'moves_v1'
--   ORDER BY s.created_at;
--   COMMIT;
-- Allowed rows are sessions that guard c accepted: previews, and sessions scored or void
-- before the switch. A suspected race row is a non-preview session that was not terminal at
-- the switch: a launch or staff session on an image without the fence froze moves_v1. A
-- later write to a scored or void row also moves updated_at, so check such a row by hand.
-- A suspected race row from a run: if it is a Task 1 with a Task 2 to come, that Task 2 launches
-- on steps_v1 and its score job fails, because its Task 1 score is retired (L539). With
-- improvement_bonus on, the group's run CSV rows show bonus_status scoring_protocol_retired. Remedy: revoke the group's Task 2 participant (its row exists once
-- the person opens the Task 1 report), and tell the owner. Since L539, no moves_v1 row can
-- score.
-- No revert: since L539, a moves_v1 session cannot score.
BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
-- The migration owner has NOBYPASSRLS; scope forced RLS to the family's tenant.
SET LOCAL app.current_tenant_id = 'org_example-scoring';

DO $$
DECLARE
    target_family CONSTANT text := '11111111-1111-4111-8111-111111111111';
    target_runs CONSTANT text[] := ARRAY[
        '22222222-2222-4222-8222-222222222222',
        '33333333-3333-4333-8333-333333333333'
    ];
    target_binding CONSTANT jsonb := '{"id": "study1", "binding_sha256": "aa619117abd8b23878de32601abea37b4d4b1e3c56f7320030ae9463f57422c2", "facts_sha256": "88e0e064308ceb10677a6deec05a8d47706124e22eb5abd98370dd73efd48ce7"}';
    old_protocol text;
    n integer;
    active_count integer;
    submitted_count integer;
    preview_count integer;
    older_count integer;
    older_active integer;
    older_submitted integer;
    open_runs text;
BEGIN
    SELECT tf.flow_config::jsonb ->> 'scoring_protocol' INTO old_protocol
    FROM public.task_families tf
    WHERE tf.id = target_family
    FOR UPDATE;
    GET DIAGNOSTICS n = ROW_COUNT;
    IF n <> 1 OR old_protocol IS DISTINCT FROM 'moves_v1' THEN
        -- A legacy flow_config stores no scoring_protocol key.
        RAISE EXCEPTION 'recovery-day-steps-switch: guard a (family on moves_v1) refused: 0 of 1 family on moves_v1 (%)',
            CASE WHEN n = 0 THEN 'family not found' ELSE 'scoring_protocol ' || coalesce(old_protocol, 'legacy') END;
    END IF;

    SELECT count(*) INTO n
    FROM (
        SELECT 1 FROM public.assessment_runs r
        WHERE r.id = ANY (target_runs)
          AND r.task_family_id = target_family
          AND r.status <> 'closed'
        FOR SHARE
    ) locked;
    IF n <> cardinality(target_runs) THEN
        RAISE EXCEPTION 'recovery-day-steps-switch: guard b (both runs open on the family) refused: % of % runs',
            n, cardinality(target_runs);
    END IF;

    -- A preview has no run and no Task 2, so it does not refuse; the message still counts it.
    SELECT count(*) FILTER (WHERE s.recent),
           count(*) FILTER (WHERE s.recent AND s.status = 'active'),
           count(*) FILTER (WHERE s.recent AND s.status = 'submitted'),
           count(*) FILTER (WHERE s.is_preview),
           count(*) FILTER (WHERE NOT s.is_preview AND NOT s.recent),
           count(*) FILTER (WHERE NOT s.is_preview AND NOT s.recent AND s.status = 'active'),
           count(*) FILTER (WHERE NOT s.is_preview AND NOT s.recent AND s.status = 'submitted')
    INTO n, active_count, submitted_count, preview_count, older_count, older_active, older_submitted
    FROM (
        SELECT s.status, s.is_preview,
               NOT s.is_preview AND greatest(s.created_at, s.updated_at, (
                   SELECT max(e.created_at) FROM public.event_logs e
                   WHERE e.tenant_id = s.tenant_id AND e.session_id = s.id AND e.actor = 'candidate'
               ), (
                   -- A score start writes score_runs, not sessions or event_logs.
                   SELECT max(r.created_at) FROM public.score_runs r
                   WHERE r.tenant_id = s.tenant_id AND r.session_id = s.id
                     AND r.mode IS DISTINCT FROM 'lab_import'
               )) > now() - interval '24 hours' AS recent
        FROM public.sessions s
        WHERE s.task_family_id = target_family
          AND s.status NOT IN ('scored', 'void')
    ) s;
    IF n <> 0 THEN
        RAISE EXCEPTION 'recovery-day-steps-switch: guard c (no session active in the last 24 hours and not yet scored or expired) refused: % sessions (% active, % submitted, % other); % previews not counted',
            n, active_count, submitted_count, n - active_count - submitted_count, preview_count;
    END IF;

    SELECT count(*) INTO n
    FROM public.assessment_participants p1
    JOIN public.assessment_runs r ON r.tenant_id = p1.tenant_id AND r.id = p1.run_id
    JOIN public.sessions s1 ON s1.tenant_id = p1.tenant_id AND s1.id = p1.session_id
    WHERE p1.task_family_id = target_family
      -- _ensure_next_assessment_attempt: only a baseline_evidence row whose run has a later attempt.
      AND p1.attempt_role = 'baseline_evidence'
      AND coalesce(p1.attempt_index, 1) <
          CASE WHEN json_typeof(r.attempt_keys) = 'array' THEN json_array_length(r.attempt_keys) ELSE 0 END
      AND p1.revoked_at IS NULL
      AND s1.status IN ('submitted', 'scored')
      AND r.status <> 'closed'
      AND (p1.launched_at IS NULL OR p1.launched_at > now() - interval '24 hours')
      AND NOT EXISTS (
          SELECT 1 FROM public.assessment_participants p2
          WHERE p2.tenant_id = p1.tenant_id
            AND p2.run_id = p1.run_id
            AND p2.attempt_group_id = p1.attempt_group_id
            AND p2.attempt_index = coalesce(p1.attempt_index, 1) + 1
            AND (p2.session_id IS NOT NULL OR p2.revoked_at IS NOT NULL)
      );
    IF n <> 0 THEN
        RAISE EXCEPTION 'recovery-day-steps-switch: guard d (no attempt group with Task 1 done and an open Task 2 launch) refused: % attempt groups',
            n;
    END IF;

    UPDATE public.task_families tf
    SET flow_config = (
        tf.flow_config::jsonb
        || jsonb_build_object('scoring_protocol', 'steps_v1', 'scoring_binding', target_binding)
    )::json
    WHERE tf.id = target_family;
    GET DIAGNOSTICS n = ROW_COUNT;
    IF n <> 1 THEN
        RAISE EXCEPTION 'recovery-day-steps-switch: expected to update 1 family, updated %', n;
    END IF;

    SELECT string_agg(r.id, ', ' ORDER BY r.id) INTO open_runs
    FROM public.assessment_runs r
    WHERE r.task_family_id = target_family
      AND r.status <> 'closed';
    RAISE NOTICE 'recovery-day-steps-switch: guard c left % open sessions with no activity in 24 hours as they are (% active, % submitted, % other)',
        older_count, older_active, older_submitted, older_count - older_active - older_submitted;
    RAISE NOTICE 'recovery-day-steps-switch: family % scoring_protocol % -> steps_v1 (binding %); runs not closed on the family: %',
        target_family, old_protocol, target_binding ->> 'id', open_runs;
END $$;

COMMIT;
