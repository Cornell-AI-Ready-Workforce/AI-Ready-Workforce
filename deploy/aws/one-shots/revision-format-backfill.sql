-- Workspace formats: 20261102_0001_revision_format, step 2 of 3. Repeat until revision-format-validate.sql succeeds;
-- run it again after the roll. The order is in revision-format.sql.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN ('20261102_0001_revision_format', '20261104_0001_hot_json_columns', '20261107_0001_thought_heading', '20261110_0001_rubric_writes', '20261110_0002_job_idempotency', '20261110_0003_assignment_modes')) <> 1
            FROM alembic_version) THEN
        RAISE EXCEPTION 'alembic_version was not one of 20261102_0001_revision_format, 20261104_0001_hot_json_columns, 20261107_0001_thought_heading, 20261110_0001_rubric_writes, 20261110_0002_job_idempotency, 20261110_0003_assignment_modes before this one-shot';
    END IF;
END $$;

DO $$
DECLARE
    tenant text;
    previous_tenant text := current_setting('app.current_tenant_id', true);
    remaining integer := NULLIF(CAST(COALESCE(NULLIF(current_setting('aiw.revision_format_batch', true), ''), '5000') AS integer), 0);
    filled integer;
BEGIN
    -- An isolated data plane has no organizations rows; Alembic binds its tenant (migration_tenant_id).
    FOR tenant IN SELECT id FROM organizations UNION SELECT bound FROM (
            SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '') AS bound) AS b
            WHERE bound IS NOT NULL ORDER BY 1 LOOP
        EXIT WHEN remaining = 0;
        PERFORM set_config('app.current_tenant_id', tenant, true);
        WITH derived AS (
            SELECT r.revision_id, CASE
                WHEN m.marker IN ('document_v1', 'deck_html_v1', 'output_html_v1', 'source_html_v1') THEN m.marker
                WHEN m.kind IS NOT NULL AND m.kind <> 'null' AND NOT (
                    m.kind = 'string' AND lower(btrim(m.marker, E' \t\n\r\f\v')) IN ('full', 'summary')
                ) THEN CASE WHEN c.present THEN NULL ELSE 'purged_unknown' END
                WHEN NOT c.present THEN 'purged_unknown'
                WHEN json_typeof(e.content) = 'object' AND e.content ->> 'encoding' = 'base64'
                    AND json_typeof(e.content -> 'data') = 'string'
                    AND ARRAY(SELECT DISTINCT key FROM json_object_keys(e.content) AS key ORDER BY key)
                        = ARRAY['data', 'encoding'] THEN 'binary'
                WHEN json_typeof(e.content) = 'object' AND e.content ->> 'schema_version' = 'document_v1'
                    THEN 'document_v1'
                ELSE COALESCE(by_type.format, by_extension.format, 'text')
            END AS format
            FROM candidate_workspace_artifact_revisions AS r
            JOIN candidate_workspace_artifacts AS a
                ON a.tenant_id = r.tenant_id AND a.artifact_id = r.artifact_id
            -- json readers decode \u0000 escapes in unrelated strings and fail; escape them first.
            -- Paired backslashes stay literal. OFFSET 0 keeps the escape to one pass per row.
            CROSS JOIN LATERAL (SELECT CAST(CASE WHEN strpos(CAST(r.content AS text), '\u0000') > 0 THEN regexp_replace(CAST(r.content AS text),
                    '(?<!\\)((?:\\\\)*)\\u0000', '\1\\\\u0000', 'g') ELSE CAST(r.content AS text) END AS json) AS content,
                CAST(CASE WHEN strpos(CAST(r.metadata AS text), '\u0000') > 0 THEN regexp_replace(CAST(r.metadata AS text),
                    '(?<!\\)((?:\\\\)*)\\u0000', '\1\\\\u0000', 'g') ELSE CAST(r.metadata AS text) END AS json) AS metadata OFFSET 0) AS e
            CROSS JOIN LATERAL (SELECT e.metadata ->> 'content_mode' AS marker,
                                       json_typeof(e.metadata -> 'content_mode') AS kind) AS m
            CROSS JOIN LATERAL (SELECT e.content IS NOT NULL AND json_typeof(e.content) <> 'null' AS present) AS c
            CROSS JOIN LATERAL (SELECT btrim(regexp_replace(replace(btrim(COALESCE(
                -- As registry.py: a truthy path reads as text (a non-string one never ends in a data
                -- extension); a falsy one (null, '', 0, false, [], {}) gives way to the title.
                CASE json_typeof(e.metadata -> 'path')
                    WHEN 'string' THEN NULLIF(e.metadata ->> 'path', '')
                    WHEN 'number' THEN CASE WHEN CAST(e.metadata ->> 'path' AS numeric) <> 0 THEN e.metadata ->> 'path' END
                    WHEN 'boolean' THEN CASE WHEN e.metadata ->> 'path' = 'true' THEN 'True' END
                    WHEN 'array' THEN CASE WHEN json_array_length(e.metadata -> 'path') > 0 THEN e.metadata ->> 'path' END
                    WHEN 'object' THEN CASE WHEN EXISTS (SELECT FROM json_object_keys(e.metadata -> 'path'))
                        THEN e.metadata ->> 'path' END
                END,
                NULLIF(a.title, ''), ''), E' \t\n\r\f\v'), '\', '/'), '^.*/', ''), E' \t\n\r\f\v') AS name) AS n
            LEFT JOIN (VALUES ('csv', 'csv'), ('json', 'json'), ('xlsx', 'workbook'), ('xls', 'workbook'),
                              ('html', 'html_text'), ('htm', 'html_text')) AS by_type(key, format)
                ON by_type.key = lower(btrim(a.artifact_type, E' \t\n\r\f\v'))
            LEFT JOIN (VALUES ('csv', 'csv'), ('json', 'json'), ('xlsx', 'workbook'), ('xls', 'workbook'),
                              ('html', 'html_text'), ('htm', 'html_text')) AS by_extension(key, format)
                ON strpos(n.name, '.') > 0
                AND by_extension.key = lower(btrim(regexp_replace(n.name, '^.*\.', ''), E' \t\n\r\f\v'))
            WHERE r.tenant_id = tenant AND r.format IS NULL
        ), batch AS (
            SELECT revision_id, format FROM derived WHERE format IS NOT NULL LIMIT remaining
        )
        UPDATE candidate_workspace_artifact_revisions AS r SET format = batch.format
        FROM batch
        WHERE r.tenant_id = tenant AND r.revision_id = batch.revision_id;
        GET DIAGNOSTICS filled = ROW_COUNT;
        remaining := remaining - filled;
    END LOOP;
    PERFORM set_config('app.current_tenant_id', COALESCE(previous_tenant, ''), true);
END $$;

COMMIT;
