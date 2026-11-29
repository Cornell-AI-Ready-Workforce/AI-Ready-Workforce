"""Promote the frozen case identity and the report's score result id to typed columns.

Production runs five one-shots in the order that deploy/aws/one-shots/README.md gives:
hot-json-columns.sql, hot-json-columns-index.sql, hot-json-columns-backfill.sql (before and
after the roll), hot-json-columns-not-null.sql and hot-json-columns-validate.sql. This migration
runs the same SQL in one transaction, with one unlimited backfill pass, for development, test
and isolated databases.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261104_0001_hot_json_columns"
down_revision = "20261102_0001_revision_format"
branch_labels = None
depends_on = None

# AssessmentFormat in app/schemas/cases.py; a test checks the set.
ASSESSMENT_FORMATS = ("analysis_simulation", "case_study", "sql_proficiency", "facilitator_feedback")
# require_instrument_snapshot in app/schemas/instrument_integrity.py; a test checks the set.
SNAPSHOT_KEYS = (
    "snapshot_version", "task_family", "variant", "task_prompt", "pack", "rubric",
    "flow_config", "attempt", "simulation_spec", "session_scoring_policy",
)
NOT_NULL = (
    ("sessions", "instrument_case_id"), ("sessions", "instrument_case_title"),
    ("sessions", "instrument_assessment_format"), ("reports", "score_result_id"),
)
INDEX = "ix_sessions_tenant_instrument_case"

# Nullable columns: the previous image writes rows without them until the roll ends. Metadata only.
COLUMN_SQL = """ALTER TABLE public.sessions ADD COLUMN instrument_case_id varchar(36),
    ADD COLUMN instrument_case_title varchar(255), ADD COLUMN instrument_assessment_format varchar(64);
ALTER TABLE public.reports ADD COLUMN score_result_id varchar(36);
"""

INDEX_SQL = f"CREATE INDEX CONCURRENTLY {INDEX} ON public.sessions (tenant_id, instrument_case_id);\n"

_HEX = "[0-9a-fA-F]"
_UUID = f"{_HEX}{{8}}-{_HEX}{{4}}-{_HEX}{{4}}-{_HEX}{{4}}-{_HEX}{{12}}"
# A json reader decodes every string in the document and fails on a \u0000 escape or a lone
# surrogate escape. hot_json_escape adds a backslash before each, so the escape reads as text;
# an escape after an odd run of backslashes is already text, and a low surrogate pairs only with
# a high surrogate escape that is not itself text. The alternate spelling differs
# from the first only where an escape was replaced, so a projected field that differs between
# the two held a NUL or a lone surrogate, which the runtime refuses.
# \x3a spells a colon because SQLAlchemy text() reads :name as a bind parameter.
_ESCAPABLE = (rf"\\u0000|\\u[dD][89abAB]{_HEX}{{2}}(?!\\u[dD][c-fC-F]{_HEX}{{2}})"
              rf"|(?<!(?:^|[^\\])(?:\\\\)*\\u[dD][89abAB]{_HEX}{{2}})\\u[dD][c-fC-F]{_HEX}{{2}}")
SYNC_SQL = r"""CREATE OR REPLACE FUNCTION public.hot_json_escape(raw text, alternate boolean) RETURNS text
LANGUAGE sql IMMUTABLE AS $fn$
SELECT CASE WHEN strpos(raw, '\u') > 0 AND raw ~ '\\u(0000|[dD][89a-fA-F])' THEN regexp_replace(raw,
    '(?<!\\)((?:\\\\)*)(""" + _ESCAPABLE + r""")', CASE WHEN alternate THEN '\1\\\\\\\2' ELSE '\1\\\2' END, 'g')
    ELSE raw END
$fn$;

-- The SQL form of validated_snapshot_case (app/schemas/instrument_integrity.py) for the fields
-- these columns hold: the snapshot envelope, the case id as Pydantic parses a UUID, a string title
-- of at most 255 characters, a string scenario, the assessment format or its default, and the case
-- tenant under both names. Other CaseSpec fields are checked at write time only. Each OFFSET 0
-- keeps the planner from pulling up a subquery, so each spelling of the escape and each parse
-- run once per call.
CREATE OR REPLACE FUNCTION public.hot_json_session_case(snapshot json, tenant text,
    OUT case_id text, OUT title text, OUT assessment_format text) LANGUAGE sql STABLE AS $fn$
SELECT CASE WHEN v.valid THEN CAST(CAST(regexp_replace(a.c ->> 'id', '^urn\x3auuid\x3a|[{}]', '', 'g') AS uuid) AS text) END,
    CASE WHEN v.valid THEN a.c ->> 'title' END,
    CASE WHEN v.valid THEN COALESCE(a.c ->> 'assessment_format', 'analysis_simulation') END
FROM (SELECT q.raw, q.escaped <> q.raw AS changed, CAST(q.escaped AS json) AS doc FROM (SELECT CAST(snapshot AS text) AS raw,
    public.hot_json_escape(CAST(snapshot AS text), false) AS escaped OFFSET 0) AS q OFFSET 0) AS e
CROSS JOIN LATERAL (SELECT CASE WHEN json_typeof(e.doc) = 'object' THEN e.doc -> 'case' END AS c OFFSET 0) AS a
CROSS JOIN LATERAL (SELECT CASE WHEN e.changed THEN CAST(public.hot_json_escape(e.raw, true) AS json) -> 'case' END AS c OFFSET 0) AS b
CROSS JOIN LATERAL (SELECT COALESCE(
    CAST(e.doc AS jsonb) ?& ARRAY[""" + ", ".join(f"'{key}'" for key in SNAPSHOT_KEYS) + r"""]
    AND json_typeof(a.c) = 'object'
    AND json_typeof(a.c -> 'id') = 'string'
    AND (a.c ->> 'id') ~ '^(""" + f"{_UUID}|\\{{{_UUID}\\}}|urn\\x3auuid\\x3a{_UUID}|{_HEX}{{32}}" + r""")$'
    AND json_typeof(a.c -> 'title') = 'string' AND char_length(a.c ->> 'title') <= 255
    AND json_typeof(a.c -> 'scenario') = 'string'
    AND (a.c -> 'assessment_format' IS NULL OR (json_typeof(a.c -> 'assessment_format') = 'string'
        AND a.c ->> 'assessment_format' IN (""" + ", ".join(f"'{name}'" for name in ASSESSMENT_FORMATS) + r""")))
    AND json_typeof(a.c -> 'tenant_id') = 'string' AND a.c ->> 'tenant_id' = tenant
    AND (a.c -> 'organization_id' IS NULL OR (json_typeof(a.c -> 'organization_id') = 'string'
        AND a.c ->> 'organization_id' = tenant))
    AND (NOT e.changed OR (b.c ->> 'id', b.c ->> 'title', b.c ->> 'assessment_format', b.c ->> 'tenant_id', b.c ->> 'organization_id')
        IS NOT DISTINCT FROM (a.c ->> 'id', a.c ->> 'title', a.c ->> 'assessment_format', a.c ->> 'tenant_id', a.c ->> 'organization_id')),
    false) AS valid OFFSET 0) AS v
$fn$;

-- The SQL form of the ReportModel write listener (app/models/score_reports.py): a non-empty
-- string score_result.id that fits the column.
CREATE OR REPLACE FUNCTION public.hot_json_report_result_id(payload json) RETURNS text LANGUAGE sql STABLE AS $fn$
SELECT CASE WHEN json_typeof(a.id) = 'string' AND char_length(a.id #>> '{}') BETWEEN 1 AND 36
    AND (NOT e.changed OR CAST(public.hot_json_escape(e.raw, true) AS json) #>> '{score_result,id}' IS NOT DISTINCT FROM a.id #>> '{}')
    THEN a.id #>> '{}' END
FROM (SELECT q.raw, q.escaped <> q.raw AS changed, CAST(q.escaped AS json) AS doc FROM (SELECT CAST(payload AS text) AS raw,
    public.hot_json_escape(CAST(payload AS text), false) AS escaped OFFSET 0) AS q OFFSET 0) AS e
CROSS JOIN LATERAL (SELECT e.doc -> 'score_result' -> 'id' AS id OFFSET 0) AS a
$fn$;

-- A document that the SQL cannot read gives NULL columns; its error, which quotes the document, stays here.
CREATE OR REPLACE FUNCTION public.hot_json_session_columns(snapshot json, tenant text, OUT case_id text,
    OUT title text, OUT assessment_format text, OUT unreadable boolean) LANGUAGE plpgsql STABLE AS $fn$
BEGIN
    SELECT d.case_id, d.title, d.assessment_format INTO case_id, title, assessment_format
        FROM public.hot_json_session_case(snapshot, tenant) AS d;
    unreadable := false;
EXCEPTION WHEN untranslatable_character OR invalid_text_representation THEN
    unreadable := true;
END $fn$;

CREATE OR REPLACE FUNCTION public.hot_json_report_columns(payload json, OUT score_result_id text,
    OUT unreadable boolean) LANGUAGE plpgsql STABLE AS $fn$
BEGIN
    score_result_id := public.hot_json_report_result_id(payload);
    unreadable := false;
EXCEPTION WHEN untranslatable_character OR invalid_text_representation THEN
    unreadable := true;
END $fn$;

-- Until the validate step, every write from either image takes its columns from its JSON.
CREATE OR REPLACE FUNCTION public.hot_json_sessions_sync() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    SELECT d.case_id, d.title, d.assessment_format
        INTO NEW.instrument_case_id, NEW.instrument_case_title, NEW.instrument_assessment_format
        FROM public.hot_json_session_columns(NEW.instrument_snapshot, NEW.tenant_id) AS d;
    RETURN NEW;
END $fn$;

CREATE OR REPLACE FUNCTION public.hot_json_reports_sync() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    NEW.score_result_id := (SELECT d.score_result_id FROM public.hot_json_report_columns(NEW.payload) AS d);
    RETURN NEW;
END $fn$;

CREATE OR REPLACE TRIGGER hot_json_sessions_sync BEFORE INSERT OR UPDATE OF instrument_snapshot, tenant_id,
    instrument_case_id, instrument_case_title, instrument_assessment_format ON public.sessions
    FOR EACH ROW EXECUTE FUNCTION public.hot_json_sessions_sync();
CREATE OR REPLACE TRIGGER hot_json_reports_sync BEFORE INSERT OR UPDATE OF payload, score_result_id ON public.reports
    FOR EACH ROW EXECUTE FUNCTION public.hot_json_reports_sync();
"""

DROP_SYNC_SQL = """DROP TRIGGER IF EXISTS hot_json_sessions_sync ON public.sessions;
DROP TRIGGER IF EXISTS hot_json_reports_sync ON public.reports;
DROP FUNCTION IF EXISTS public.hot_json_sessions_sync(), public.hot_json_reports_sync(),
    public.hot_json_session_columns(json, text), public.hot_json_report_columns(json),
    public.hot_json_session_case(json, text), public.hot_json_report_result_id(json), public.hot_json_escape(text, boolean);
"""

INDEX_GUARD_SQL = f"""DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_index WHERE indexrelid = to_regclass('public.{INDEX}') AND indisvalid) THEN
        RAISE EXCEPTION 'hot-json-columns: {INDEX} is missing or INVALID; run hot-json-columns-index-drop.sql, then hot-json-columns-index.sql';
    END IF;
END $$;
"""

# differs: the columns are not what the JSON gives. unreadable: the SQL cannot read the JSON.
_SESSIONS = """
            SELECT CAST(s.id AS text) AS id, d.case_id, d.title, d.assessment_format, d.unreadable,
                (s.instrument_case_id, s.instrument_case_title, s.instrument_assessment_format)
                    IS DISTINCT FROM (d.case_id, d.title, d.assessment_format) AS differs
            FROM sessions AS s CROSS JOIN LATERAL public.hot_json_session_columns(s.instrument_snapshot, s.tenant_id) AS d
            WHERE s.tenant_id = tenant
"""
_REPORTS = """
            SELECT CAST(r.session_id AS text) AS session_id, d.score_result_id, d.unreadable,
                r.score_result_id IS DISTINCT FROM d.score_result_id AS differs
            FROM reports AS r CROSS JOIN LATERAL public.hot_json_report_columns(r.payload) AS d
            WHERE r.tenant_id = tenant
"""


def _escaped(column):
    return f"CAST(public.hot_json_escape(CAST({column} AS text), false) AS json)"


# A report's embedded score_result must equal the score_results row its new column names,
# because staff reads now take the score from that row instead of the report payload.
_MISMATCHED = r"""
            SELECT r.session_id FROM reports AS r
            CROSS JOIN LATERAL (SELECT """ + _escaped("r.payload") + r""" -> 'score_result' AS embedded OFFSET 0) AS p
            LEFT JOIN score_results AS s ON s.tenant_id = r.tenant_id AND s.id = r.score_result_id
            CROSS JOIN LATERAL (SELECT """ + _escaped("s.trigger_codes") + r""" AS trigger_codes,
                """ + _escaped("s.dimension_scores") + r""" AS dimension_scores OFFSET 0) AS t
            WHERE r.tenant_id = tenant AND r.score_result_id IS NOT NULL AND NOT COALESCE(
                s.session_id = r.session_id AND p.embedded ->> 'id' = s.id
                AND CASE WHEN json_typeof(p.embedded -> 'overall_score') = 'null' THEN s.overall_score IS NULL
                    WHEN json_typeof(p.embedded -> 'overall_score') = 'number'
                        AND pg_input_is_valid(p.embedded ->> 'overall_score', 'double precision')
                        THEN CAST(p.embedded ->> 'overall_score' AS double precision) = s.overall_score
                    ELSE false END
                AND CASE WHEN json_typeof(p.embedded -> 'scored_at') = 'string'
                        AND pg_input_is_valid(p.embedded ->> 'scored_at', 'timestamptz')
                        THEN CAST(p.embedded ->> 'scored_at' AS timestamptz) = s.scored_at
                    ELSE false END
                AND CASE WHEN json_typeof(p.embedded -> 'needs_human_review') = 'boolean'
                        THEN CAST(p.embedded ->> 'needs_human_review' AS boolean) = s.needs_human_review
                    ELSE false END
                AND CAST(p.embedded -> 'trigger_codes' AS jsonb) = CAST(t.trigger_codes AS jsonb)
                AND CAST(p.embedded -> 'dimension_scores' AS jsonb) = CAST(t.dimension_scores AS jsonb)
                -- Legacy ScoreResult serialization omits its default protocol.
                AND CASE WHEN p.embedded -> 'scoring_protocol' IS NULL THEN 'legacy'
                    WHEN json_typeof(p.embedded -> 'scoring_protocol') = 'string'
                        THEN p.embedded ->> 'scoring_protocol' END = s.scoring_protocol, false)
"""

_TENANTS = """
    -- An isolated data plane has no organizations rows; Alembic binds its tenant (migration_tenant_id).
    FOR tenant IN SELECT id FROM organizations UNION SELECT bound FROM (
            SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '') AS bound) AS b
            WHERE bound IS NOT NULL ORDER BY 1 LOOP"""


def _per_tenant(declarations, body, after):
    return ("DO $$\nDECLARE\n    tenant text;\n    previous_tenant text := current_setting('app.current_tenant_id', true);\n"
            + declarations + "BEGIN" + _TENANTS + "\n        PERFORM set_config('app.current_tenant_id', tenant, true);"
            + body + "    END LOOP;\n    PERFORM set_config('app.current_tenant_id', COALESCE(previous_tenant, ''), true);\n"
            + after + "END $$;\n")


# Refused: the runtime refuses the row. The ID lists name rows for repair, with no document text.
_COUNTS = """
        SELECT sessions_pending + count(*) FILTER (WHERE case_id IS NOT NULL AND differs),
               sessions_refused + count(*) FILTER (WHERE case_id IS NULL AND NOT unreadable),
               sessions_unreadable + count(*) FILTER (WHERE unreadable),
               session_ids || COALESCE((array_agg(id ORDER BY id) FILTER (WHERE case_id IS NULL))[1:20], '{}')
            INTO sessions_pending, sessions_refused, sessions_unreadable, session_ids FROM (""" + _SESSIONS + """        ) AS derived;
        SELECT reports_pending + count(*) FILTER (WHERE score_result_id IS NOT NULL AND differs),
               reports_refused + count(*) FILTER (WHERE score_result_id IS NULL AND NOT unreadable),
               reports_unreadable + count(*) FILTER (WHERE unreadable),
               report_ids || COALESCE((array_agg(session_id ORDER BY session_id) FILTER (WHERE score_result_id IS NULL))[1:20], '{}')
            INTO reports_pending, reports_refused, reports_unreadable, report_ids FROM (""" + _REPORTS + """        ) AS derived;
"""
_COUNTERS = "".join(f"    {name} bigint := 0;\n" for name in (
    "sessions_pending", "sessions_refused", "sessions_unreadable", "reports_pending", "reports_refused",
    "reports_unreadable")) + "    session_ids text[] := '{}';\n    report_ids text[] := '{}';\n"
_PENDING = """    IF sessions_pending + reports_pending > 0 THEN
        RAISE EXCEPTION USING MESSAGE = 'hot-json-columns: ' || sessions_pending || ' sessions and ' || reports_pending
            || ' reports still differ from their JSON; run hot-json-columns-backfill.sql again';
    END IF;
    IF sessions_refused + reports_refused + sessions_unreadable + reports_unreadable > 0 THEN
        RAISE EXCEPTION USING MESSAGE = 'hot-json-columns: the runtime refuses ' || sessions_refused || ' sessions and '
            || reports_refused || ' reports, and ' || sessions_unreadable || ' sessions and ' || reports_unreadable
            || ' reports cannot be read as JSON; repair these rows. Sessions: '
            || COALESCE(NULLIF(array_to_string(session_ids[1:20], ', '), ''), 'none') || '. Reports, by session ID: '
            || COALESCE(NULLIF(array_to_string(report_ids[1:20], ', '), ''), 'none') || '.';
    END IF;
"""

# One run fixes at most aiw.hot_json_batch rows (default 500) whose columns differ from their
# JSON, tenant by tenant. Each fixed row stays locked until the run commits, and request writes
# wait 5 s for a lock, so a batch stays small; 0 removes the limit. The sync trigger recomputes
# each updated row from its current JSON.
BACKFILL_SQL = _per_tenant("""    remaining integer := NULLIF(CAST(COALESCE(NULLIF(current_setting('aiw.hot_json_batch', true), ''), '500') AS integer), 0);
    filled integer;
""", """
        EXIT WHEN remaining = 0;
        WITH derived AS (""" + _SESSIONS + """        ), batch AS (
            SELECT * FROM derived WHERE case_id IS NOT NULL AND differs LIMIT remaining
        )
        UPDATE sessions AS s SET instrument_case_id = batch.case_id, instrument_case_title = batch.title,
            instrument_assessment_format = batch.assessment_format
        FROM batch
        WHERE s.tenant_id = tenant AND s.id = batch.id;
        GET DIAGNOSTICS filled = ROW_COUNT;
        remaining := remaining - filled;
        EXIT WHEN remaining = 0;
        WITH derived AS (""" + _REPORTS + """        ), batch AS (
            SELECT * FROM derived WHERE score_result_id IS NOT NULL AND differs LIMIT remaining
        )
        UPDATE reports AS r SET score_result_id = batch.score_result_id
        FROM batch
        WHERE r.tenant_id = tenant AND r.session_id = batch.session_id;
        GET DIAGNOSTICS filled = ROW_COUNT;
        remaining := remaining - filled;
""", "")

# Fails while a backfill run is still needed, so the operator repeats it until it exits 0, and
# while a row needs a repair.
REMAINING_SQL = _per_tenant(_COUNTERS, _COUNTS, _PENDING)

# Refuses what REMAINING_SQL refuses, then a report that differs from its score result (that
# check reads every report's JSON, so it runs second). Then adds NOT NULL constraints that
# existing rows meet later (VALIDATE_SQL): metadata only.
NOT_NULL_SQL = INDEX_GUARD_SQL + REMAINING_SQL + _per_tenant("""    mismatched text[] := '{}';
""", """
        mismatched := mismatched || ARRAY(SELECT CAST(session_id AS text) FROM (""" + _MISMATCHED + """        ) AS m ORDER BY 1);
""", """    IF cardinality(mismatched) > 0 THEN
        RAISE EXCEPTION USING MESSAGE = 'hot-json-columns: ' || cardinality(mismatched)
            || ' reports differ from their score result; repair these rows. Reports, by session ID: '
            || array_to_string(mismatched[1:20], ', ') || '.';
    END IF;
""") + "\n".join(
    f"ALTER TABLE public.{table} ADD CONSTRAINT {table}_{column}_not_null NOT NULL {column} NOT VALID;"
    for table, column in NOT_NULL
) + "\n"

# SHARE UPDATE EXCLUSIVE: reads and writes continue while each table is scanned.
VALIDATE_SQL = "\n".join(
    f"ALTER TABLE public.{table} VALIDATE CONSTRAINT {table}_{column}_not_null;" for table, column in NOT_NULL
) + "\n"


def upgrade():
    op.execute(COLUMN_SQL)
    op.execute(SYNC_SQL)
    # Alembic runs every step in one transaction, which CONCURRENTLY cannot join; that
    # transaction holds the constraint locks until it commits, so a plain build costs nothing more.
    op.execute(INDEX_SQL.replace(" CONCURRENTLY", "", 1))
    # tenant_migration binds the tenant of an isolated data plane; the shared plane binds none.
    config = op.get_context().config
    tenant = config.attributes.get("migration_tenant_id") if config is not None else None
    op.execute(sa.text("SELECT set_config('aiw.migration_tenant_id', :tenant, true)").bindparams(tenant=tenant or ""))
    op.execute("SELECT set_config('aiw.hot_json_batch', '0', true)")
    op.execute(INDEX_GUARD_SQL)
    op.execute(BACKFILL_SQL)
    op.execute(REMAINING_SQL)
    op.execute(NOT_NULL_SQL)
    op.execute(VALIDATE_SQL)
    op.execute(DROP_SYNC_SQL)


def downgrade():
    op.execute(DROP_SYNC_SQL)
    op.drop_index(INDEX, table_name="sessions", if_exists=True)
    op.drop_column("reports", "score_result_id")
    for column in ("instrument_assessment_format", "instrument_case_title", "instrument_case_id"):
        op.drop_column("sessions", column)
