"""Record each workspace revision's resolved format, so a purge keeps it.

Production runs the three one-shots revision-format.sql, revision-format-backfill.sql
(repeated) and revision-format-validate.sql; their headers give the order. This
migration runs the same SQL in one transaction, with one unlimited backfill pass,
for development and test databases.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261102_0001_revision_format"
down_revision = "20261102_0001_scenario_revs"
branch_labels = None
depends_on = None

# STORED_FORMATS in app/content/formats/spec.py plus the HTML formats of later tracks; a test checks the subset.
FORMATS = (
    "text", "csv", "json", "workbook", "html_text", "binary",
    "document_v1", "deck_html_v1", "output_html_v1", "source_html_v1", "purged_unknown",
)
TABLE = "public.candidate_workspace_artifact_revisions"
# Metadata only: a nullable column and a CHECK that existing rows meet later (VALIDATE_SQL).
COLUMN_SQL = (
    f"ALTER TABLE {TABLE} ADD COLUMN format varchar(32);\n"
    f"ALTER TABLE {TABLE} ADD CONSTRAINT ck_candidate_workspace_revision_format\n"
    "    CHECK (format IN (" + ", ".join(f"'{name}'" for name in FORMATS) + ")) NOT VALID;\n"
)

# The SQL form of app/content/formats/registry.py resolve_format, for rows without a format.
# A purged body keeps a format only through its content-mode marker; otherwise it is
# purged_unknown. A body with an unknown content mode derives no format and keeps NULL;
# the API returns format_unknown for it. Every format marker, output_html_v1 and source_html_v1
# included, names its format, retained or purged.
_DERIVED = r"""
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
"""

# One run fills at most aiw.revision_format_batch rows (default 5000), tenant by tenant
# under row locks, so it ends within the one-shot statement timeout; 0 removes the limit.
BACKFILL_SQL = r"""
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
        WITH derived AS (""" + _DERIVED + r"""        ), batch AS (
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
"""

# Refuses while any row still derives a format, so VALIDATE_SQL runs on a complete backfill.
PENDING_SQL = r"""
DO $$
DECLARE
    tenant text;
    previous_tenant text := current_setting('app.current_tenant_id', true);
    pending bigint := 0;
BEGIN
    -- An isolated data plane has no organizations rows; Alembic binds its tenant (migration_tenant_id).
    FOR tenant IN SELECT id FROM organizations UNION SELECT bound FROM (
            SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '') AS bound) AS b
            WHERE bound IS NOT NULL ORDER BY 1 LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        pending := pending + (SELECT count(*) FROM (""" + _DERIVED + r"""        ) AS derived WHERE derived.format IS NOT NULL);
    END LOOP;
    PERFORM set_config('app.current_tenant_id', COALESCE(previous_tenant, ''), true);
    IF pending > 0 THEN
        RAISE EXCEPTION USING MESSAGE = 'revision-format: ' || pending || ' revisions still need a format; run revision-format-backfill.sql again';
    END IF;
END $$;
"""

# SHARE UPDATE EXCLUSIVE: reads and writes continue while the table is scanned.
VALIDATE_SQL = f"ALTER TABLE {TABLE} VALIDATE CONSTRAINT ck_candidate_workspace_revision_format;\n"


def upgrade():
    op.execute(COLUMN_SQL)
    # tenant_migration binds the tenant of an isolated data plane; the shared plane binds none.
    config = op.get_context().config
    tenant = config.attributes.get("migration_tenant_id") if config is not None else None
    op.execute(sa.text("SELECT set_config('aiw.migration_tenant_id', :tenant, true)").bindparams(tenant=tenant or ""))
    op.execute("SELECT set_config('aiw.revision_format_batch', '0', true)")
    op.execute(BACKFILL_SQL)
    op.execute(PENDING_SQL)
    op.execute(VALIDATE_SQL)


def downgrade():
    op.drop_constraint("ck_candidate_workspace_revision_format", "candidate_workspace_artifact_revisions", type_="check")
    op.drop_column("candidate_workspace_artifact_revisions", "format")
