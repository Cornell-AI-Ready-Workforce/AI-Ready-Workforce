-- Lifecycle census: read only, ends in ROLLBACK. Counts the production rows that phase 1 needs before it adds status
-- CHECKs on sessions, job_runs and job_attempts, removes the 60-second recovery rule, and types tenant ai_policy.
-- NOTICE lines hold counts, status values, tenant ids, key names and setting names only. Tenant tables are read tenant
-- by tenant: it cannot lift FORCE ROW LEVEL SECURITY in a read-only transaction, so it sees registered tenants only.
-- Tenant counts use a tenant_id index. JSON reads: one key of sessions.policy for submitted sessions, and the
-- tenant_configs ai_policy key names and sso_config; no payload, snapshot or response column. A free-text name (an
-- ai_policy key, a status outside the declared set) prints only when it matches the printable pattern below; other
-- statuses print as unprintable and other keys as a count. A JSON value whose stored text holds a \u0000 escape is
-- not parsed: the unparsable json line counts it per column. Any other JSON data error stops the run with a fixed
-- message and no row text.
-- Run: deploy/aws/release_fast_lane.sh schema-one-shot-lifecycle-census-read <sha>, at alembic_version
-- 20261110_0002_job_idempotency (after the phase 0 one-shots), 20261110_0003_assignment_modes,
-- 20261111_0001_judge_checkpoints, 20261115_0001_score_promotions,
-- 20261113_0001_call_metrics, or 20261202_0001_query_indexes and the job constraint and dispatch revisions. The output is the
-- lifecycle-census-read: NOTICE lines in the task log.
BEGIN;
SET TRANSACTION READ ONLY;
-- Read only: it takes ACCESS SHARE locks only. It gives up instead of queueing behind a schema lock.
SET LOCAL statement_timeout = '300s';
SET LOCAL lock_timeout = '5s';

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN (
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
    -- The values that code writes (no CHECK or Literal declares them). Sessions: insert active; submit and the
    -- deadline freeze write submitted; finalize writes scored; revoke writes void. ready and in_progress are in
    -- CANDIDATE_MUTABLE_SESSION_STATUSES but no code writes them. Jobs and attempts: services/jobs.py.
    declared jsonb := '{"sessions": ["active", "scored", "submitted", "void"],
        "job_runs": ["completed", "failed_permanent", "pending", "retrying", "running"],
        "job_attempts": ["completed", "failed", "interrupted", "running"]}';
    tenant text;
    tenants integer := 0;
    found_table text[] := '{}';
    found_tenant text[] := '{}';
    found_status text[] := '{}';
    found_count bigint[] := '{}';
    multi_running bigint := 0;
    no_event bigint := 0;
    no_score_job bigint := 0;
    policy_keys text[] := '{}';
    sso_on integer := 0;
    sso_off integer := 0;
    sso_none integer := 0;
    no_config integer := 0;
    item record;
    config record;
    counts record;
    table_name text;
    allowed text[];
    estimate text;
    printable text := '^[a-z][a-z0-9_]{0,39}$';
    nul text := E'\\u0000';
    found_nul bigint;
    nul_policy bigint := 0;
    nul_ai_policy integer := 0;
    nul_sso_config integer := 0;
    stored record;
    label text;
BEGIN
    -- Registered tenants, as in rubric-global-read.sql: the GLOBAL_SHARED registries and the tenant that Alembic binds
    -- on an isolated data plane (migration_tenant_id).
    FOR tenant IN SELECT id FROM public.organizations UNION SELECT tenant_id FROM public.tenant_public_profiles
            UNION SELECT tenant_id FROM public.job_dispatch_summary UNION SELECT bound FROM (
            SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '') AS bound) AS b
            WHERE bound IS NOT NULL ORDER BY 1 LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        tenants := tenants + 1;
        FOR item IN SELECT x.t, CASE WHEN x.status COLLATE "C" ~ printable THEN x.status ELSE 'unprintable' END
                AS status, sum(x.n)::bigint AS n FROM (
                SELECT 'sessions' AS t, status, count(*) AS n FROM public.sessions WHERE tenant_id = tenant GROUP BY status
                UNION ALL SELECT 'job_runs', status, count(*) FROM public.job_runs WHERE tenant_id = tenant GROUP BY status
                UNION ALL SELECT 'job_attempts', status, count(*) FROM public.job_attempts
                    WHERE tenant_id = tenant GROUP BY status) AS x GROUP BY 1, 2 LOOP
            found_table := found_table || item.t;
            found_tenant := found_tenant || tenant;
            found_status := found_status || item.status;
            found_count := found_count || item.n;
        END LOOP;
        multi_running := multi_running + (SELECT count(*) FROM (SELECT job_id FROM public.job_attempts
            WHERE tenant_id = tenant AND status = 'running' GROUP BY job_id HAVING count(*) > 1) AS m);
        -- The 60-second recovery rule (_reconcile_interrupted_freeze in services/session_timebox.py) heals a
        -- submitted session that has been quiet for 60 s or more (updated_at <= now() - 60 s) and either has no
        -- session_submitted event, or has the event, is an assessment session (policy assessment_mode) and has no
        -- submit-owned score job (get_submit_owned_live_score_job: score/session/target id, scope <tenant>:score,
        -- key score-session-<id>). The read path also requires a passed deadline; run close does not. The deadline
        -- is not evaluated here, so each count is an upper bound for the read path. Neither path is counted for a
        -- tenant that is not registered; the planner estimate beside each table total shows such rows.
        -- A JSON value whose stored text holds a \u0000 escape is counted and never parsed: a parse would fail and
        -- quote the value in the error context. Any other data error stops the run with a message that has no row text.
        BEGIN
            SELECT count(*) INTO found_nul FROM public.sessions AS s WHERE s.tenant_id = tenant
                AND s.status = 'submitted' AND s.updated_at <= now() - interval '60 seconds'
                AND strpos(s.policy::text, nul) > 0;
            nul_policy := nul_policy + found_nul;
            SELECT count(*) FILTER (WHERE NOT x.submitted_event) AS missing_event,
                    count(*) FILTER (WHERE x.submitted_event AND x.assessment AND NOT x.score_job) AS missing_job
                INTO counts FROM (SELECT
                    EXISTS (SELECT 1 FROM public.event_logs AS e WHERE e.tenant_id = tenant AND e.session_id = s.id
                        AND e.event_type = 'session_submitted') AS submitted_event,
                    s.policy ->> 'assessment_mode' = 'assessment' AS assessment,
                    EXISTS (SELECT 1 FROM public.job_runs AS j WHERE j.tenant_id = tenant AND j.job_type = 'score'
                        AND j.target_type = 'session' AND j.target_id = s.id
                        AND j.idempotency_scope = tenant || ':score'
                        AND j.idempotency_key = 'score-session-' || s.id) AS score_job
                FROM public.sessions AS s WHERE s.tenant_id = tenant AND s.status = 'submitted'
                    AND s.updated_at <= now() - interval '60 seconds' AND strpos(s.policy::text, nul) = 0) AS x;
            no_event := no_event + counts.missing_event;
            no_score_job := no_score_job + counts.missing_job;
            SELECT strpos(c.ai_policy::text, nul) > 0 AS ai_nul, strpos(c.sso_config::text, nul) > 0 AS sso_nul
                INTO stored FROM public.tenant_configs AS c WHERE c.tenant_id = tenant;
            IF NOT FOUND THEN
                no_config := no_config + 1;
            ELSE
                -- Key names only.
                IF stored.ai_nul THEN
                    nul_ai_policy := nul_ai_policy + 1;
                ELSE
                    SELECT CASE WHEN json_typeof(c.ai_policy) = 'object' THEN (SELECT '{' || COALESCE(string_agg(k,
                            ',' ORDER BY k COLLATE "C") FILTER (WHERE k COLLATE "C" ~ printable), '') || '} other '
                            || count(*) FILTER (WHERE NOT k COLLATE "C" ~ printable)
                            FROM (SELECT DISTINCT json_object_keys(c.ai_policy) AS k) AS d) ELSE 'not an object' END
                        INTO label FROM public.tenant_configs AS c WHERE c.tenant_id = tenant;
                    policy_keys := policy_keys || label;
                END IF;
                -- SSO follows oidc.py: an empty sso_config is no SSO; auto_provision is Python truthiness.
                IF stored.sso_nul THEN
                    nul_sso_config := nul_sso_config + 1;
                ELSE
                    SELECT CASE WHEN json_typeof(c.sso_config) = 'object' THEN NOT EXISTS (
                            SELECT 1 FROM json_object_keys(c.sso_config)) ELSE true END AS no_sso,
                        CASE json_typeof(c.sso_config -> 'auto_provision')
                            WHEN 'boolean' THEN (c.sso_config -> 'auto_provision')::text = 'true'
                            WHEN 'number' THEN (c.sso_config -> 'auto_provision')::text::numeric <> 0
                            WHEN 'string' THEN (c.sso_config -> 'auto_provision')::text <> '""'
                            WHEN 'array' THEN json_array_length(c.sso_config -> 'auto_provision') > 0
                            WHEN 'object' THEN EXISTS (SELECT 1 FROM json_object_keys(c.sso_config -> 'auto_provision'))
                            ELSE false END AS auto_provision
                        INTO config FROM public.tenant_configs AS c WHERE c.tenant_id = tenant;
                    IF config.no_sso THEN
                        sso_none := sso_none + 1;
                    ELSIF config.auto_provision THEN
                        sso_on := sso_on + 1;
                    ELSE
                        sso_off := sso_off + 1;
                    END IF;
                END IF;
            END IF;
        EXCEPTION WHEN data_exception THEN
            RAISE EXCEPTION 'lifecycle-census-read: a JSON read failed; the row text is withheld';
        END;
    END LOOP;

    FOREACH table_name IN ARRAY ARRAY['sessions', 'job_runs', 'job_attempts'] LOOP
        allowed := ARRAY(SELECT jsonb_array_elements_text(declared -> table_name));
        SELECT COALESCE(sum(total), 0) AS total, COALESCE(string_agg(status || ' ' || total, ', '
                ORDER BY status COLLATE "C"), 'none') AS list INTO counts
            FROM (SELECT u.status, sum(u.n) AS total FROM unnest(found_table, found_status, found_count) AS u(t, status, n)
                WHERE u.t = table_name GROUP BY u.status) AS g;
        -- pg_class is not under RLS: reltuples counts every tenant; -1 means never analyzed.
        SELECT CASE WHEN reltuples < 0 THEN 'unknown' ELSE round(reltuples)::bigint::text END INTO estimate
            FROM pg_catalog.pg_class WHERE oid = to_regclass('public.' || table_name);
        RAISE NOTICE USING MESSAGE = 'lifecycle-census-read: ' || table_name || ' ' || counts.total
            || ' (planner estimate ' || estimate || '); status ' || counts.list;
        FOR item IN SELECT u.tenant, u.status, u.n FROM unnest(found_table, found_tenant, found_status, found_count)
                AS u(t, tenant, status, n) WHERE u.t = table_name AND NOT u.status = ANY(allowed)
                ORDER BY u.status COLLATE "C", u.tenant COLLATE "C" LOOP
            RAISE NOTICE USING MESSAGE = 'lifecycle-census-read:   ' || table_name || ' status ' || item.status
                || ' outside ' || array_to_string(allowed, ', ') || ': tenant ' || item.tenant || ' ' || item.n;
        END LOOP;
    END LOOP;
    RAISE NOTICE USING MESSAGE = 'lifecycle-census-read: job_runs with more than one running attempt ' || multi_running;
    RAISE NOTICE USING MESSAGE = 'lifecycle-census-read: interrupted submissions quiet 60 s or more '
        || '(upper bound, deadline not evaluated; unparsable policy excluded): '
        || 'no session_submitted event ' || no_event || '; assessment with the event and no score job ' || no_score_job;
    RAISE NOTICE USING MESSAGE = 'lifecycle-census-read: unparsable json: sessions.policy of quiet submitted '
        || nul_policy || '; ai_policy ' || nul_ai_policy || '; sso_config ' || nul_sso_config;
    FOR item IN SELECT k, count(*) AS n FROM unnest(policy_keys) AS k GROUP BY k ORDER BY k COLLATE "C" LOOP
        RAISE NOTICE USING MESSAGE = 'lifecycle-census-read: ai_policy keys ' || item.k || ': tenants ' || item.n;
    END LOOP;
    RAISE NOTICE USING MESSAGE = 'lifecycle-census-read: sso auto_provision on ' || sso_on || '; off ' || sso_off
        || '; no sso_config ' || sso_none || '; no tenant_configs row ' || no_config;
    -- memberships has no row level security (an IDENTITY table): this count covers every tenant. ix_memberships_role.
    SELECT count(*) AS total, count(*) FILTER (WHERE is_active) AS active INTO counts
        FROM public.memberships WHERE role = 'admin';
    RAISE NOTICE USING MESSAGE = 'lifecycle-census-read: memberships role admin ' || counts.total || '; active '
        || counts.active;
    RAISE NOTICE USING MESSAGE = 'lifecycle-census-read: ' || tenants || ' registered tenants; registered tenants only; '
        || 'memberships count every tenant';
END $$;
ROLLBACK;
