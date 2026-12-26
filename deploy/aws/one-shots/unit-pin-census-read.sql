-- Read-only inventory of stored scoring units and sessions that may still use them.
-- The runbook defines the NOTICE fields and the limits of the census.
BEGIN;
SET TRANSACTION READ ONLY, ISOLATION LEVEL REPEATABLE READ;
SET LOCAL statement_timeout = '300s';
SET LOCAL lock_timeout = '5s';
SET LOCAL TIME ZONE 'UTC';
SET LOCAL DateStyle = 'ISO, YMD';
SET LOCAL search_path = pg_catalog, public;
SET LOCAL row_security = on;

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN (
                '20261113_0001_call_metrics', '20261202_0001_query_indexes',
                '20261209_0001_job_status_checks',
                '20261209_0002_job_attempt_rules',
                '20261209_0003_dispatch_summary',
                '20261217_0001_tryout_keys',
                '20261218_0001_result_per_run',
                '20261225_0001_queue_indexes'
            )) <> 1 FROM alembic_version) THEN
        RAISE EXCEPTION USING ERRCODE = 'UPC01',
            MESSAGE = 'alembic_version was not one of 20261113_0001_call_metrics, '
                || '20261202_0001_query_indexes, '
                || '20261209_0001_job_status_checks, '
                || '20261209_0002_job_attempt_rules, '
                || '20261209_0003_dispatch_summary, '
                || '20261217_0001_tryout_keys, '
                || '20261218_0001_result_per_run, '
                || '20261225_0001_queue_indexes before this one-shot';
    END IF;
EXCEPTION
    WHEN SQLSTATE 'UPC01' THEN
        RAISE;
    WHEN query_canceled OR OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'unit-pin-census: failed SQLSTATE ' || SQLSTATE;
END $$;

DO $$
DECLARE
    tenant text;
    tenant_label text;
    tenants integer := 0;
    item record;
    coverage_tables constant text[] := ARRAY[
        'assessment_participants', 'scenario_revisions', 'score_results', 'score_runs', 'sessions', 'task_families'
    ];
    counted bigint[] := array_fill(0::bigint, ARRAY[cardinality(coverage_tables)]);
    estimate text;
    tenant_pattern constant text := '^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$';
    family_pattern constant text := '^[A-Za-z0-9][A-Za-z0-9_-]{0,35}$';
    label_pattern constant text := '^[a-z][a-z0-9_]*_v[1-9][0-9]*$';
    hash_pattern constant text := '^[0-9a-f]{64}$';
    file_pattern constant text := '^[a-z0-9][a-z0-9._-]{0,91}\.(?:json|txt)$';
    package_prefix constant text := 'src/aiw_research/';
BEGIN
    -- scenario_revisions requires this actor setting in addition to the tenant binding.
    PERFORM set_config('app.actor_type', 'platform_operator', true);
    FOR tenant IN
        SELECT id FROM public.organizations
        UNION SELECT tenant_id FROM public.tenant_public_profiles
        UNION SELECT tenant_id FROM public.job_dispatch_summary
        UNION SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '')
            WHERE NULLIF(current_setting('aiw.migration_tenant_id', true), '') IS NOT NULL
        ORDER BY 1
    LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        tenant_label := CASE WHEN tenant COLLATE "C" ~ tenant_pattern THEN tenant ELSE 'unprintable' END;
        tenants := tenants + 1;

        FOR item IN
            -- Validate before casting to handle old JSON that jsonb rejects, including escaped NULs.
            -- Share the same conversion across the frozen-unit, session and open counts.
            WITH session_units AS (
                SELECT s.id, s.task_family_id, s.status, s.created_at, s.updated_at,
                    s.is_preview OR p.is_preview IS TRUE AS preview, p.attempt_index,
                    snapshot -> 'scoring_unit' AS unit,
                    snapshot #> '{flow_config,scoring_binding}' AS binding,
                    CASE WHEN snapshot IS NULL OR jsonb_typeof(snapshot) <> 'object' THEN 'unreadable'
                         WHEN NULLIF(snapshot -> 'scoring_unit', 'null'::jsonb) IS NULL THEN 'no-unit'
                         WHEN jsonb_typeof(snapshot -> 'scoring_unit') <> 'object' THEN 'unreadable'
                    END AS unit_state
                FROM public.sessions AS s
                LEFT JOIN public.assessment_participants AS p ON p.tenant_id = s.tenant_id AND p.session_id = s.id
                CROSS JOIN LATERAL (
                    SELECT CASE WHEN pg_input_is_valid(s.instrument_snapshot::text, 'jsonb')
                        THEN s.instrument_snapshot::jsonb END AS snapshot
                    -- Keep the conversion below the field projections, without storing whole snapshots.
                    OFFSET 0
                ) AS parsed
                WHERE s.tenant_id = tenant
            ), session_keys AS MATERIALIZED (
                SELECT id, task_family_id, created_at, updated_at, preview, attempt_index, unit,
                    CASE WHEN status IN ('active', 'ready', 'in_progress', 'submitted', 'scored', 'void')
                         THEN status ELSE 'other' END AS status,
                    status NOT IN ('scored', 'void') AS is_open,
                    COALESCE(unit_state, CASE WHEN length(unit ->> 'version_label') <= 32
                         AND (unit ->> 'version_label') COLLATE "C" ~ label_pattern
                         THEN unit ->> 'version_label' ELSE 'unprintable' END) AS label,
                    CASE WHEN unit ->> 'unit_sha256' IS NULL THEN '-'
                         ELSE COALESCE(substring((unit ->> 'unit_sha256') COLLATE "C" FROM hash_pattern),
                                       'unprintable') END AS sha,
                    binding ->> 'binding_sha256' AS binding_sha,
                    binding ->> 'facts_sha256' AS facts_sha
                FROM session_units
            ), frozen AS (
                SELECT DISTINCT ON (task_family_id, label, sha, binding_sha, facts_sha)
                    task_family_id, label, sha, binding_sha, facts_sha, unit
                FROM session_keys
                WHERE label NOT IN ('no-unit', 'unreadable')
                ORDER BY task_family_id, label, sha, binding_sha, facts_sha, created_at, id
            ), session_counts AS (
                SELECT task_family_id, label, sha, preview, status, count(*) AS n, max(created_at) AS newest_launch
                FROM session_keys GROUP BY task_family_id, label, sha, preview, status
            ), open_candidates AS (
                SELECT k.*,
                    k.attempt_index = 1 AND k.status <> 'void' AND NOT EXISTS (
                        SELECT 1 FROM public.assessment_participants AS next_p
                        JOIN public.sessions AS next_s ON next_s.tenant_id = next_p.tenant_id
                            AND next_s.id = next_p.session_id
                        WHERE next_p.tenant_id = tenant AND next_p.source_session_id = k.id
                            AND next_p.attempt_index = 2 AND NOT next_p.is_preview AND NOT next_s.is_preview
                    ) AS between_tasks
                FROM session_keys AS k WHERE NOT preview
            ), family_payloads AS MATERIALIZED (
                SELECT tf.id, tf.version, tf.status,
                    CASE WHEN pg_input_is_valid(tf.scoring_config::text, 'jsonb')
                        THEN tf.scoring_config::jsonb END AS unit,
                    CASE WHEN pg_input_is_valid(tf.flow_config::text, 'jsonb')
                        THEN tf.flow_config::jsonb -> 'scoring_binding' END AS binding
                FROM public.task_families AS tf WHERE tf.tenant_id = tenant
            ), family_units AS (
                SELECT id AS task_family_id, version::text, 'family' AS source,
                    CASE WHEN status IN ('generated', 'approved', 'published', 'review_changes_requested')
                         THEN status ELSE 'other' END AS status,
                    CASE WHEN NULLIF(unit, 'null'::jsonb) IS NULL OR jsonb_typeof(unit) <> 'object' THEN 'unreadable'
                         WHEN unit = '{}'::jsonb THEN 'no-unit'
                         WHEN length(unit ->> 'version_label') <= 32
                             AND (unit ->> 'version_label') COLLATE "C" ~ label_pattern THEN unit ->> 'version_label'
                         ELSE 'unprintable' END AS label,
                    CASE WHEN unit = '{}'::jsonb THEN '-' ELSE COALESCE(canonical.sha, 'unprintable') END AS sha,
                    unit, binding ->> 'binding_sha256' AS binding_sha, binding ->> 'facts_sha256' AS facts_sha
                FROM family_payloads
                LEFT JOIN LATERAL (
                    -- unit_sha256 sorts UTF-8 keys at both levels and omits null optional paths.
                    SELECT encode(sha256(convert_to(
                        '{' || string_agg(to_json(field.key)::text || ':' ||
                            CASE WHEN field.key = 'files' THEN (
                                SELECT '{' || COALESCE(string_agg(to_json(file.key)::text || ':' || file.value::text,
                                    ',' ORDER BY file.key COLLATE "C"), '') || '}'
                                FROM jsonb_each(unit -> 'files') AS file
                            ) ELSE field.value::text END,
                            ',' ORDER BY field.key COLLATE "C") || '}', 'UTF8')), 'hex') AS sha
                    FROM jsonb_each(CASE WHEN jsonb_typeof(unit) = 'object'
                        AND unit ?& ARRAY['version_label', 'rubric', 'binding', 'files']
                        AND jsonb_typeof(unit -> 'files') = 'object'
                        AND NOT jsonb_path_exists(unit, '$.files.* ? (@.type() != "string")')
                        THEN unit END) AS field
                    WHERE NOT (field.key IN ('tiers', 'wording') AND field.value = 'null'::jsonb)
                    HAVING bool_and(field.key IN ('version_label', 'rubric', 'binding', 'tiers', 'wording', 'files')
                        AND (field.key = 'files' OR jsonb_typeof(field.value) = 'string'))
                ) AS canonical ON true
            ), units AS (
                SELECT * FROM family_units
                UNION ALL
                SELECT task_family_id, '-', 'frozen', '-', label, sha, unit, binding_sha, facts_sha
                FROM frozen
            ), rubric_texts AS MATERIALIZED (
                SELECT u.*,
                    CASE WHEN task_family_id COLLATE "C" ~ family_pattern
                        THEN task_family_id ELSE 'unprintable' END AS family_label,
                    unit ->> 'rubric' AS rubric_path,
                    unit -> 'files' ->> (unit ->> 'rubric') AS rubric_text
                FROM units AS u
            ), rubrics AS MATERIALIZED (
                SELECT r.*,
                    CASE WHEN pg_input_is_valid(rubric_text, 'jsonb') THEN rubric_text::jsonb END AS rubric
                FROM rubric_texts AS r
            ), score_payloads AS MATERIALIZED (
                SELECT r.rubric_version, m.mode, r.scored_at,
                    r.session_record IS NOT NULL AND parsed.score_record IS NULL AS unreadable,
                    parsed.score_record #>> '{pins,rubric_sha256}' AS rubric_sha
                FROM public.score_results AS r
                JOIN public.score_runs AS m ON m.tenant_id = r.tenant_id AND m.id = r.score_run_id
                CROSS JOIN LATERAL (
                    SELECT CASE WHEN pg_input_is_valid(r.session_record::text, 'jsonb')
                        THEN r.session_record::jsonb END AS score_record
                    OFFSET 0
                ) AS parsed
                WHERE r.tenant_id = tenant AND r.scoring_protocol = 'steps_v1'
            ), scores AS (
                SELECT CASE WHEN length(rubric_version) <= 32
                             AND rubric_version COLLATE "C" ~ label_pattern THEN rubric_version
                             ELSE 'unprintable' END AS label,
                    CASE WHEN mode IN ('live', 'fixture', 'replay', 'rescore', 'lab_import') THEN mode
                         WHEN mode IS NULL THEN 'none' ELSE 'other' END AS mode,
                    CASE WHEN unreadable THEN 'unreadable'
                         WHEN rubric_sha IS NULL THEN '-'
                         ELSE COALESCE(substring(rubric_sha COLLATE "C" FROM hash_pattern), 'unprintable')
                    END AS rubric_sha, scored_at
                FROM score_payloads
            ), revision_payloads AS MATERIALIZED (
                SELECT CASE WHEN pg_input_is_valid(v.bundle, 'jsonb') THEN v.bundle::jsonb END AS bundle,
                    v.created_at
                FROM public.scenario_revisions AS v WHERE v.tenant_id = tenant
            ), revisions AS (
                SELECT CASE WHEN bundle IS NULL OR jsonb_typeof(bundle) <> 'object' THEN 'unreadable'
                         WHEN NULLIF(bundle -> 'scoring', 'null'::jsonb) IS NULL THEN 'no-unit'
                         WHEN length(bundle #>> '{scoring,version_label}') <= 32
                             AND (bundle #>> '{scoring,version_label}') COLLATE "C" ~ label_pattern
                             THEN bundle #>> '{scoring,version_label}' ELSE 'unprintable' END AS label,
                    created_at
                FROM revision_payloads
            ), revision_counts AS (
                SELECT label, count(*) AS n, max(created_at) AS newest FROM revisions GROUP BY label
            ), notices AS (
                SELECT 1 AS section, format(
                    'unit tenant=%s family=%s source=%s version=%s status=%s label=%s sha=%s rubric=%s binding=%s facts=%s',
                    tenant_label, family_label, source, version, status, label, sha,
                    CASE WHEN label = 'no-unit' THEN 'none'
                         WHEN left(rubric_path, length(package_prefix)) = package_prefix THEN
                             COALESCE(substring(regexp_replace(rubric_path, '^.*/', '') COLLATE "C" FROM file_pattern),
                                      'unprintable')
                         WHEN rubric_text IS NOT NULL THEN
                             CASE WHEN jsonb_typeof(rubric) = 'object' THEN 'unit-file' ELSE 'unit-file-unreadable' END
                         ELSE '-' END,
                    COALESCE(substring(binding_sha COLLATE "C" FROM hash_pattern),
                             CASE WHEN binding_sha IS NULL THEN '-' ELSE 'unprintable' END),
                    COALESCE(substring(facts_sha COLLATE "C" FROM hash_pattern),
                             CASE WHEN facts_sha IS NULL THEN '-' ELSE 'unprintable' END)
                ) AS line
                FROM rubrics
                UNION ALL
                SELECT 2, format('pin tenant=%s family=%s source=%s label=%s sha=%s file=%s pin=%s',
                    tenant_label, family_label, source, label, sha,
                    COALESCE(substring(regexp_replace(p.file, '^.*/', '') COLLATE "C" FROM file_pattern), 'unprintable'),
                    COALESCE(substring(p.pin COLLATE "C" FROM hash_pattern), 'unprintable'))
                FROM rubrics AS r CROSS JOIN LATERAL (
                    SELECT DISTINCT pin ->> 'file' AS file, pin ->> 'sha256' AS pin
                    FROM jsonb_path_query(r.rubric,
                        'strict $.** ? (@.type() == "object" && exists(@.file) && exists(@.sha256))') AS pin
                    WHERE left(pin ->> 'file', length(package_prefix)) = package_prefix
                ) AS p
                UNION ALL
                SELECT 3, format('sessions tenant=%s family=%s label=%s unit=%s preview=%s status=%s n=%s newest_launch=%s',
                    tenant_label, CASE WHEN task_family_id COLLATE "C" ~ family_pattern
                        THEN task_family_id ELSE 'unprintable' END, label, sha, preview, status, n, newest_launch)
                FROM session_counts
                UNION ALL
                SELECT 4, format('open tenant=%s label=%s unit=%s open=%s between=%s age<1d=%s age1-7d=%s age>7d=%s',
                    tenant_label, label, sha,
                    count(*) FILTER (WHERE is_open), count(*) FILTER (WHERE between_tasks),
                    count(*) FILTER (WHERE updated_at > now() - interval '1 day'),
                    count(*) FILTER (WHERE updated_at <= now() - interval '1 day' AND updated_at >= now() - interval '7 days'),
                    count(*) FILTER (WHERE updated_at < now() - interval '7 days'))
                FROM open_candidates WHERE is_open OR between_tasks GROUP BY label, sha
                UNION ALL
                SELECT 5, format('records tenant=%s label=%s rubric=%s mode=%s n=%s newest=%s',
                    tenant_label, label, rubric_sha, mode, count(*), max(scored_at))
                FROM scores GROUP BY label, rubric_sha, mode
                UNION ALL
                SELECT 6, format('revisions tenant=%s label=%s n=%s newest=%s',
                    tenant_label, label, n, newest)
                FROM revision_counts
            )
            SELECT section, line, NULL::bigint[] AS coverage FROM notices
            UNION ALL
            -- Match coverage_tables order. Count registered rows before section-specific filters.
            SELECT 7, NULL, ARRAY[
                (SELECT count(*) FROM public.assessment_participants AS p WHERE p.tenant_id = tenant),
                (SELECT COALESCE(sum(n), 0)::bigint FROM revision_counts),
                (SELECT count(*) FROM public.score_results AS r WHERE r.tenant_id = tenant),
                (SELECT count(*) FROM public.score_runs AS r WHERE r.tenant_id = tenant),
                (SELECT COALESCE(sum(n), 0)::bigint FROM session_counts),
                (SELECT count(*) FROM family_payloads)
            ]
            ORDER BY section, line
        LOOP
            IF item.coverage IS NULL THEN
                RAISE NOTICE 'unit-pin-census: %', item.line;
            ELSE
                FOR i IN 1..cardinality(coverage_tables) LOOP
                    counted[i] := counted[i] + item.coverage[i];
                END LOOP;
            END IF;
        END LOOP;
    END LOOP;
    RAISE NOTICE 'unit-pin-census: tenants n=%', tenants;
    FOR i IN 1..cardinality(coverage_tables) LOOP
        SELECT CASE WHEN reltuples < 0 THEN 'unknown' ELSE round(reltuples)::bigint::text END INTO estimate
        FROM pg_catalog.pg_class WHERE oid = to_regclass('public.' || coverage_tables[i]);
        RAISE NOTICE 'unit-pin-census: coverage table=% counted=% estimate=%',
            coverage_tables[i], counted[i], COALESCE(estimate, 'unknown');
    END LOOP;
EXCEPTION
    WHEN query_canceled OR OTHERS THEN
        RAISE EXCEPTION USING ERRCODE = SQLSTATE, MESSAGE = 'unit-pin-census: failed SQLSTATE ' || SQLSTATE;
END $$;
ROLLBACK;
