import os
import subprocess
import sys
import textwrap

import pytest

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_single_completion_is_invisible_to_another_tenant(runtime_role_url):
    script = textwrap.dedent('''
        from uuid import UUID, uuid4
        from fastapi.testclient import TestClient
        from app.core.config import get_settings
        from app.core.principal_context import PrincipalContext, with_principal
        from app.core.security import issue_access_token
        from app.main import app
        from app.repositories.runtime import session_repository
        from app.schemas.contracts import AssessmentRunPolicy
        from app.services.assessment_runs_lifecycle import create_assessment_run, create_assessment_participant
        from app.services.org_directory import ensure_organization
        from helpers import create_candidate_workspace_family, submit_self_assessment
        from steps_served import serve_steps

        owner, other = 'owner_' + uuid4().hex, 'other_' + uuid4().hex
        for tenant in (owner, other):
            ensure_organization(tenant)
        settings = get_settings()
        settings.study_completion_redirect_url = 'https://survey.example.test/end'
        settings.study_completion_code = 'TEST'
        def principal(tenant):
            return with_principal(PrincipalContext(tenant_id=tenant, user_id='test', actor_type='staff', roles=('admin',)))
        with principal(owner):
            family = create_candidate_workspace_family(tenant_id=owner)
            run = create_assessment_run(tenant_id=owner, title='test', status_value='active', created_by='test',
                task_family_id=family.id, attempt_keys=None, panel_study=True,
                policy=AssessmentRunPolicy(condition_assignment='fixed', feedback_condition='ai_feedback'))
            participant = create_assessment_participant(tenant_id=owner, run_id=run.id,
                participant_label='test', participant_email='test@example.test')
            settings.study_entry_run_id = str(run.id)
        client = TestClient(app)
        launch = client.post('/v1/assessment-launch', json={'token': participant.start_url.split('token=', 1)[1]})
        assert launch.status_code == 201, launch.text
        session_id = launch.json()['session_id']
        home_headers = {'Authorization': 'Bearer ' + launch.json()['access_token']}
        with principal(owner):
            session = session_repository.get_session(UUID(session_id))
            assert session.policy['attempt_role'] == 'single'
            assert len(session.instrument_snapshot['flow_config']['attempts']) == 1
            session_repository.save_session(session.model_copy(update={'status': 'submitted'}))
            submit_self_assessment(client, session_id, home_headers)
            serve_steps(session_id, tenant_id=owner)
        with principal(other):
            assert session_repository.get_session(UUID(session_id)) is None
        foreign_headers = {'Authorization': 'Bearer ' + issue_access_token(role='candidate',
            user_id=launch.json()['candidate_id'], tenant_id=other).access_token}
        base = f'/v1/assessment-sessions/{session_id}'
        assert client.get(base + '/debrief', headers=foreign_headers).status_code == 404
        assert client.post(base + '/feedback-reaction', headers=foreign_headers,
            json={'usefulness': 'very'}).status_code == 404
        reaction = client.post(base + '/feedback-reaction', headers=home_headers, json={'usefulness': 'very'})
        assert reaction.status_code == 201, reaction.text
        debrief = client.get(base + '/debrief', headers=home_headers)
        assert debrief.status_code == 200, debrief.text
        assert debrief.json()['completion_code'] is None
        assert debrief.json()['completion_redirect_url'] == 'https://survey.example.test/end?platformSessionId=' + session_id
    ''')
    env = {**os.environ, 'AIW_DATABASE_URL': runtime_role_url, 'AIW_BOOTSTRAP_AUTH_ENABLED': 'false',
           'AIW_JWT_SIGNING_KEYS': '{"v1":"tenancy-test-signing-key-00000000"}',
           'AIW_ASSESSMENT_TOKEN_SECRET': 'a' * 64, 'AIW_MODEL_PROVIDER': 'smoke',
           'PYTHONPATH': os.pathsep.join(['apps/api', 'apps/api/tests', os.environ.get('PYTHONPATH', '')])}
    result = subprocess.run([sys.executable, '-c', script], env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
