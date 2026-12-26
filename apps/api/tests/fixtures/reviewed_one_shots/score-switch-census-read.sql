-- Study 1 serving census. Counts and fixed labels only. No production run is authorized.
-- Accepts 20261115_0001_score_promotions, 20261113_0001_call_metrics, or
-- 20261202_0001_query_indexes and the job constraint and dispatch revisions.
-- Uses the same tenant and family as recovery-day-steps-switch.sql. Forced RLS stays enabled.
BEGIN;
SET TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '60s';
SET LOCAL lock_timeout = '5s';

DO $$
DECLARE
    tenant text := 'org_example-scoring';
    family text := '11111111-1111-4111-8111-111111111111';
    label text;
    n bigint;
BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN (
                '20261115_0001_score_promotions', '20261113_0001_call_metrics',
                '20261202_0001_query_indexes',
                '20261209_0001_job_status_checks',
                '20261209_0002_job_attempt_rules',
                '20261209_0003_dispatch_summary',
                '20261217_0001_tryout_keys',
                '20261218_0001_result_per_run',
                '20261225_0001_queue_indexes'
            )) <> 1 FROM alembic_version) THEN
        RAISE EXCEPTION 'score_switch_census_head_mismatch';
    END IF;
    PERFORM set_config('app.current_tenant_id', tenant, true);
    SELECT count(*) INTO n FROM sessions WHERE tenant_id = tenant AND task_family_id = family;
    RAISE NOTICE 'score-switch-census: sessions %', n;
    FOR label IN SELECT unnest(ARRAY['moves_v1', 'steps_v1', 'none', 'other']) LOOP
        SELECT count(*) INTO n FROM sessions AS s
        LEFT JOIN score_runs AS r ON r.tenant_id = s.tenant_id AND r.session_id = s.id
            AND r.is_current AND r.status = 'completed'
        LEFT JOIN score_results AS v ON v.tenant_id = r.tenant_id AND v.score_run_id = r.id
        WHERE s.tenant_id = tenant AND s.task_family_id = family
            AND CASE WHEN v.id IS NULL THEN 'none'
                WHEN v.scoring_protocol IN ('moves_v1', 'steps_v1') THEN v.scoring_protocol ELSE 'other' END = label;
        RAISE NOTICE 'score-switch-census: served % %', label, n;
    END LOOP;
    FOR label IN SELECT unnest(ARRAY['moves_v1', 'steps_v1', 'unset', 'malformed', 'nul-excluded', 'other']) LOOP
        WITH snapshots AS MATERIALIZED (
            SELECT strpos(instrument_snapshot::text, E'\\u0000') > 0 AS excluded,
                CASE WHEN strpos(instrument_snapshot::text, E'\\u0000') > 0 THEN '{}'::json
                    ELSE instrument_snapshot END AS snapshot
            FROM sessions WHERE tenant_id = tenant AND task_family_id = family
        )
        SELECT count(*) INTO n FROM snapshots WHERE CASE
            WHEN excluded THEN 'nul-excluded'
            WHEN json_typeof(snapshot -> 'flow_config') IS DISTINCT FROM 'object' THEN 'malformed'
            WHEN snapshot #>> '{flow_config,scoring_protocol}' IS NULL THEN 'unset'
            WHEN snapshot #>> '{flow_config,scoring_protocol}' IN ('moves_v1', 'steps_v1')
                THEN snapshot #>> '{flow_config,scoring_protocol}' ELSE 'other' END = label;
        RAISE NOTICE 'score-switch-census: frozen % %', label, n;
    END LOOP;
    FOR label IN SELECT unnest(ARRAY['recovery_day_v1', 'recovery_day_v3', 'other']) LOOP
        SELECT count(DISTINCT s.id) INTO n FROM sessions AS s
        JOIN score_results AS v ON v.tenant_id = s.tenant_id AND v.session_id = s.id
        JOIN score_runs AS r ON r.tenant_id = v.tenant_id AND r.id = v.score_run_id
        WHERE s.tenant_id = tenant AND s.task_family_id = family AND r.mode = 'lab_import'
            AND CASE WHEN v.rubric_version IN ('recovery_day_v1', 'recovery_day_v3')
                THEN v.rubric_version ELSE 'other' END = label;
        RAISE NOTICE 'score-switch-census: stored % %', label, n;
    END LOOP;
END $$;
ROLLBACK;
