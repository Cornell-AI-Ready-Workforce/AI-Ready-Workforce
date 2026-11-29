"""Raw session inserts for isolation tests that bypass repository launch."""
import json

from sqlalchemy import text


def insert_session(connection, *, session_id, tenant_id, task_family_id, case_id, now,
                   candidate_id='cand', status='active'):
    case = {'id': case_id, 'title': 'Seed', 'assessment_format': 'analysis_simulation'}
    connection.execute(text("""INSERT INTO sessions (
        id, tenant_id, task_family_id, candidate_id, status, instrument_snapshot,
        instrument_case_id, instrument_case_title, instrument_assessment_format,
        policy, config_snapshot, created_at, updated_at
    ) VALUES (
        :id, :tenant, :family, :candidate, :status, cast(:snapshot AS json),
        :case_id, :title, :format, '{}'::json, '{}'::json, :now, :now
    )"""), {'id': session_id, 'tenant': tenant_id, 'family': task_family_id,
            'candidate': candidate_id, 'status': status, 'snapshot': json.dumps({'case': case}),
            'case_id': case_id, 'title': case['title'], 'format': case['assessment_format'], 'now': now})
