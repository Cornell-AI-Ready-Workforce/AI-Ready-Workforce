"""SQL inputs of the employer cohort counts."""
from sqlalchemy import text



# Match Python str.strip for participant identities.
WHITESPACE = " \t\n\r\v\f\x1c\x1d\x1e\x1f\x85\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"


def statistics_query(records, sql: str, **parameters):
    return text(f"SELECT * FROM ({sql}) statistics").bindparams(**parameters).columns().add_cte(records)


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
