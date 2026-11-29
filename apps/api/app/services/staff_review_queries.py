"""SQL inputs shared by reviewer and anchor statistics."""
from sqlalchemy import DateTime, Float, Integer, JSON, String, column, text

from app.schemas.score_protocols import retired_protocol_sql


# Match Python str.strip for existing dimension labels and participant identities.
WHITESPACE = " \t\n\r\v\f\x1c\x1d\x1e\x1f\x85\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"

# L539: a retired stored result gives no model score to fall back to or compare with.
RETIRED_RESULT = retired_protocol_sql("result.scoring_protocol")
SERVED_RESULT = f"NOT ({RETIRED_RESULT})"

def exact_float_sql(value: str) -> str:
    # float -> numeric drops binary precision. Decode the finite score so SQL
    # sums retain Python's compensated-sum result and decimal rounding boundary.
    # OFFSET 0 prevents repeated expression expansion during planner inlining.
    return f"""(SELECT sign(v)::numeric * mantissa * CASE WHEN exponent < 0
              THEN power(5::numeric, -exponent) * ('1e' || exponent)::numeric
              ELSE power(2::numeric, exponent) END
              FROM (SELECT v, substring(bits from 13 for 52)::bigint::numeric
                        + CASE WHEN substring(bits from 2 for 11)::int = 0 THEN 0 ELSE 4503599627370496 END AS mantissa,
                        greatest(substring(bits from 2 for 11)::int, 1) - 1075 AS exponent
                    FROM (SELECT v, ('x' || encode(float8send(v), 'hex'))::bit(64) AS bits
                          FROM (SELECT ({value})::float8 AS v OFFSET 0) input OFFSET 0) encoded OFFSET 0) parts)"""


def rounded_sql(value: str, places: int) -> str:
    # PostgreSQL numeric rounds ties away from zero; Python uses ties-to-even.
    return f"""(SELECT CASE WHEN rounded = 0 AND get_byte(float8send(v), 0) >= 128
                           THEN '-0'::float8 ELSE rounded END
        FROM (SELECT v, (round(n, {places}) - CASE
              WHEN abs(n * {10 ** places} - trunc(n * {10 ** places})) = 0.5
                   AND mod(abs(trunc(n * {10 ** places})), 2) = 0
              THEN sign(n) / {10 ** places} ELSE 0 END)::float8 AS rounded
              FROM (SELECT v, {exact_float_sql('v')} AS n
                    FROM (SELECT ({value})::float8 AS v OFFSET 0) input OFFSET 0) exact OFFSET 0) rounded_value)"""


def five_point_sql(value: str) -> str:
    return rounded_sql(f"CASE WHEN ({value}) <= 1 THEN ({value}) * 5::float8 ELSE ({value}) END", 1)


def review_records(tenant_id: str, reviewer_id: str | None = None, anchor_id: str | None = None):
    human_score = five_point_sql("(dimension.value #>> '{}')::float8")
    overall = five_point_sql("h.override_overall_score")
    fallback = five_point_sql("result.overall_score")
    mean = rounded_sql("dimensions.mean_score", 2)
    reviewer_filter = "AND reviewer_id = :reviewer_id" if reviewer_id is not None else ""
    submission_filter = human_filter = ""
    if anchor_id is not None:
        submission_filter = """AND EXISTS (
            SELECT 1 FROM json_array_elements(submission_reviews.dimension_scores) AS score
            WHERE coalesce(nullif(btrim(regexp_replace(lower(coalesce(nullif(btrim(score->>'name', :whitespace), ''), 'Overall')),
                  '[^a-z0-9]+', '_', 'g'), '_'), ''), 'anchor') = :anchor_id)"""
        human_filter = """AND (
            EXISTS (SELECT 1 FROM json_object_keys(human_reviews.dimension_overrides) AS dimension
                WHERE coalesce(nullif(btrim(regexp_replace(lower(coalesce(nullif(btrim(dimension, :whitespace), ''), 'Overall')),
                      '[^a-z0-9]+', '_', 'g'), '_'), ''), 'anchor') = :anchor_id)
            OR (human_reviews.dimension_overrides::text = '{}' AND human_reviews.override_overall_score IS NOT NULL
                AND :anchor_id = 'overall'))"""
    sql = f"""
        WITH eligible AS NOT MATERIALIZED (
            SELECT id FROM sessions WHERE tenant_id = :tenant_id AND status != 'void' AND NOT is_preview
        ), submissions AS MATERIALIZED (
            SELECT *, row_number() OVER (ORDER BY id) AS ordinal FROM submission_reviews
            WHERE tenant_id = :tenant_id AND session_id IN (SELECT id FROM eligible) {reviewer_filter} {submission_filter}
        ), humans AS MATERIALIZED (
            SELECT *, row_number() OVER (ORDER BY session_id) AS ordinal FROM human_reviews
            WHERE tenant_id = :tenant_id AND session_id IN (SELECT id FROM eligible) {reviewer_filter} {human_filter}
              AND session_id NOT IN (SELECT session_id FROM submission_reviews
                  WHERE tenant_id = :tenant_id AND session_id IN (SELECT id FROM eligible) {reviewer_filter})
        )
        SELECT session_id, coalesce(nullif(reviewer_id, ''), 'reviewer') AS reviewer_id,
               composite_score, dimension_scores, reviewer_note AS note, created_at, 0 AS source, ordinal
        FROM submissions
        UNION ALL
        SELECT h.session_id, coalesce(nullif(h.reviewer_id, ''), 'reviewer'),
               coalesce({overall}, {mean}, {fallback}),
               CASE WHEN dimensions.scores IS NOT NULL THEN dimensions.scores
                    WHEN h.override_overall_score IS NOT NULL
                    THEN json_build_array(json_build_object('name', 'Overall', 'weight', 100,
                         'score', coalesce(nullif({overall}, 0), 0::float8)))
                    ELSE '[]'::json END,
               h.notes_markdown, h.updated_at, 1, h.ordinal
        FROM humans h
        LEFT JOIN reports report ON report.tenant_id = :tenant_id AND report.session_id = h.session_id
        LEFT JOIN score_results result ON result.tenant_id = :tenant_id AND result.id = report.score_result_id
            AND {SERVED_RESULT}
        CROSS JOIN LATERAL (
            SELECT json_agg(json_build_object('name', dimension.key, 'weight', 0,
                           'score', coalesce(nullif(dimension.score, 0), 0::float8))) AS scores,
                   sum({exact_float_sql('dimension.score')})::float8 / count(*) AS mean_score
            FROM (SELECT dimension.key, {human_score} AS score
                  FROM json_each(CASE WHEN json_typeof(h.dimension_overrides) = 'object'
                                      THEN h.dimension_overrides ELSE '{{}}'::json END) AS dimension OFFSET 0) dimension
        ) dimensions
        WHERE dimensions.scores IS NOT NULL OR h.override_overall_score IS NOT NULL
              OR coalesce(h.notes_markdown, '') != ''
    """
    parameters = {"tenant_id": tenant_id}
    if reviewer_id is not None:
        parameters["reviewer_id"] = reviewer_id
    if anchor_id is not None:
        parameters.update(anchor_id=anchor_id, whitespace=WHITESPACE)
    return text(sql).bindparams(**parameters).columns(
        column("session_id", String), column("reviewer_id", String), column("composite_score", Float),
        column("dimension_scores", JSON), column("note", String), column("created_at", DateTime(timezone=True)),
        column("source", Integer), column("ordinal", Integer),
    ).cte("review_records")


def statistics_query(records, sql: str, **parameters):
    return text(f"SELECT * FROM ({sql}) statistics").bindparams(**parameters).columns().add_cte(records)


def cohort_counts(records, tenant_id: str):
    return statistics_query(records, f"""
        WITH labels AS (
            SELECT DISTINCT ON (session_id) session_id, coalesce(nullif(cohort_id, ''), 'default') AS cohort_id
            FROM (SELECT session_id, cohort_id, row_number() OVER () AS ordinal FROM calibration_scores
                  WHERE tenant_id = :cohort_tenant AND session_id IN (SELECT session_id FROM {records.name})) scores
            ORDER BY session_id, ordinal
        )
        SELECT coalesce(labels.cohort_id, 'default'), count(*) FROM {records.name} records
        LEFT JOIN labels USING (session_id) WHERE records.composite_score IS NOT NULL
        GROUP BY coalesce(labels.cohort_id, 'default') ORDER BY coalesce(labels.cohort_id, 'default')
    """, cohort_tenant=tenant_id)


def anchor_events(records, anchor_id: str):
    return statistics_query(records, """
        SELECT records.*, coalesce(nullif(btrim(score->>'name', :whitespace), ''), 'Overall') AS label,
               coalesce((score->>'score')::float8, 0) AS score, dimension_ordinal
        FROM review_records records, json_array_elements(records.dimension_scores) WITH ORDINALITY AS dimensions(score, dimension_ordinal)
        WHERE coalesce(nullif(btrim(regexp_replace(lower(coalesce(nullif(btrim(score->>'name', :whitespace), ''), 'Overall')),
              '[^a-z0-9]+', '_', 'g'), '_'), ''), 'anchor') = :anchor_id
    """, whitespace=WHITESPACE, anchor_id=anchor_id).cte("anchor_events")


def dimension_bias(records, tenant_id: str):
    model_score = five_point_sql("(model.value #>> '{}')::float8")
    delta = rounded_sql(f"coalesce((score->>'score')::float8, 0) - {model_score}", 2)
    return statistics_query(records, f"""
        WITH deltas AS (
            SELECT coalesce(nullif(score->>'name', ''), 'Overall') AS name, {delta} AS delta
            FROM review_records records
            JOIN reports report ON report.tenant_id = :report_tenant AND report.session_id = records.session_id
            JOIN score_results result ON result.tenant_id = :report_tenant AND result.id = report.score_result_id
                AND {SERVED_RESULT}
            CROSS JOIN LATERAL json_array_elements(records.dimension_scores) AS score
            CROSS JOIN LATERAL (
                SELECT * FROM json_each(result.dimension_scores) AS model
                WHERE model.key = coalesce(nullif(score->>'name', ''), 'Overall')
                   OR lower(model.key) = replace(lower(coalesce(nullif(score->>'name', ''), 'Overall')), ' ', '_')
                   OR lower(replace(model.key, '_', ' ')) = lower(coalesce(nullif(score->>'name', ''), 'Overall'))
                LIMIT 1
            ) model
            WHERE records.composite_score IS NOT NULL
        )
        SELECT name, sum({exact_float_sql('delta')})::float8, count(*) FROM deltas
        WHERE delta IS NOT NULL GROUP BY name ORDER BY name
    """, report_tenant=tenant_id)


def retired_score_sessions(records, tenant_id: str):
    """The scored records' sessions whose served result is retired: dimension_bias leaves them out (L541)."""
    return statistics_query(records, f"""
        SELECT count(DISTINCT records.session_id) FROM review_records records
        JOIN reports report ON report.tenant_id = :report_tenant AND report.session_id = records.session_id
        JOIN score_results result ON result.tenant_id = :report_tenant AND result.id = report.score_result_id
            AND {RETIRED_RESULT}
        WHERE records.composite_score IS NOT NULL
    """, report_tenant=tenant_id)


def assessment_identity_sessions(tenant_id: str, eligible):
    # Follow the same source chains as
    # participant_identity._assessment_identities, without returning every ID.
    eligible = eligible.cte("identity_eligible").prefix_with("MATERIALIZED")
    return statistics_query(eligible, """
        WITH RECURSIVE selected_participants AS (
            SELECT id FROM assessment_participants
            WHERE tenant_id = :identity_tenant AND session_id IN (SELECT session_id FROM identity_eligible)
            UNION
            SELECT id FROM assessment_participants
            WHERE tenant_id = :identity_tenant AND attempt_group_id != '' AND attempt_group_id IN (
                SELECT attempt_group_id FROM assessment_participants
                WHERE tenant_id = :identity_tenant AND session_id IN (SELECT session_id FROM identity_eligible))
        ), participants AS MATERIALIZED (
            SELECT p.*, coalesce(nullif(attempt_group_id, ''), 'participant:' || p.id) AS group_id
            FROM assessment_participants p
            WHERE tenant_id = :identity_tenant AND NOT is_preview
              AND run_id IN (SELECT id FROM assessment_runs WHERE tenant_id = :identity_tenant)
              AND p.id IN (SELECT id FROM selected_participants)
        ), walks AS (
            SELECT id AS start_id, id AS root_id, group_id, source_session_id, ARRAY[]::text[] AS visited
            FROM participants WHERE revoked_at IS NULL
            UNION ALL
            SELECT w.start_id, p.id, w.group_id, p.source_session_id, w.visited || w.source_session_id::text
            FROM walks w JOIN participants p ON p.group_id = w.group_id AND p.session_id = w.source_session_id
            WHERE w.source_session_id IS NOT NULL AND NOT w.source_session_id = ANY(w.visited)
        ), roots AS (
            SELECT DISTINCT ON (w.group_id) w.group_id, p.participant_label
            FROM walks w JOIN participants p ON p.id = w.root_id
            WHERE w.source_session_id IS NULL OR w.source_session_id = ANY(w.visited)
               OR NOT EXISTS (SELECT 1 FROM participants source
                              WHERE source.group_id = w.group_id AND source.session_id = w.source_session_id)
            ORDER BY w.group_id, coalesce(p.attempt_index, CASE WHEN p.source_session_id IS NULL THEN 1 ELSE 2147483647 END),
                     p.created_at, p.id
        )
        SELECT p.session_id
        FROM participants p JOIN roots USING (group_id)
        WHERE p.revoked_at IS NULL AND p.session_id IS NOT NULL
          AND btrim(roots.participant_label, :identity_whitespace) != ''
    """, identity_tenant=tenant_id, identity_whitespace=WHITESPACE).cte("identity_sessions")
