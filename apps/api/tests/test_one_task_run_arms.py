import pytest
from sqlalchemy import func, select

from app.db.session import SessionLocal
from app.models.assessments import AssessmentRunModel, ScenarioAssignmentModel
from app.models.instruments import TaskFamilyModel
from helpers import create_candidate_workspace_family, create_two_attempt_candidate_workspace_family
from scenario_bundle_fixtures import bundle_library, imported, smoke_bundle, two_attempt_bundle
from test_ws23_organizations import create_org

__all__ = ['bundle_library']

ARMS = ['ai_feedback', 'self_reflection', 'randomized', 'ai_feedback_chat']


def arm_policy(arm):
    return ({'condition_assignment': 'randomized'} if arm == 'randomized' else
            {'condition_assignment': 'fixed', 'feedback_condition': arm})


@pytest.mark.parametrize('task_count', [1, 2])
@pytest.mark.parametrize('arm', ARMS)
def test_scenario_assignment_requires_two_tasks_for_other_arms(
    client, operator_headers, bundle_library, task_count, arm,
):
    scenario_id = imported(client, operator_headers, smoke_bundle() if task_count == 1 else two_attempt_bundle())
    org = create_org(client, operator_headers)
    tenant_id = org['organization_id']
    response = client.post(f'/v1/operator/organizations/{tenant_id}/scenarios',
        headers={**operator_headers, 'Idempotency-Key': 'arm'},
        json={'scenario_id': scenario_id, **arm_policy(arm)})
    if task_count == 2 or arm in ('ai_feedback', 'ai_feedback_chat'):
        assert response.status_code == 201, response.text
        assert response.json()['condition_assignment'] == arm_policy(arm)['condition_assignment']
        assert response.json()['feedback_condition'] == (None if arm == 'randomized' else arm)
    else:
        assert response.status_code == 409, response.text
        assert response.json()['error_code'] == 'feedback_arm_requires_two_tasks'
        with SessionLocal() as db:
            for model, column in ((TaskFamilyModel, TaskFamilyModel.tenant_id),
                                  (AssessmentRunModel, AssessmentRunModel.organization_id),
                                  (ScenarioAssignmentModel, ScenarioAssignmentModel.tenant_id)):
                assert db.scalar(select(func.count()).select_from(model).where(column == tenant_id)) == 0


def create_run(client, admin_headers, family_task_count, task_count, arm='ai_feedback'):
    family = (create_candidate_workspace_family() if family_task_count == 1 else
              create_two_attempt_candidate_workspace_family())
    return client.post('/v1/assessment-runs', headers=admin_headers, json={
        'title': 'Arms', 'task_family_id': str(family.id), 'policy': arm_policy(arm),
        'attempt_keys': [attempt.key for attempt in family.flow_config.attempts[:task_count]]})


@pytest.mark.parametrize('family_task_count, task_count', [(1, 1), (2, 2), (2, 1)])
@pytest.mark.parametrize('arm', ARMS)
def test_direct_run_creation_requires_two_tasks_for_other_arms(client, admin_headers, family_task_count, task_count, arm):
    response = create_run(client, admin_headers, family_task_count, task_count, arm)
    if task_count == 2 or arm in ('ai_feedback', 'ai_feedback_chat'):
        assert response.status_code == 201, response.text
        assert len(response.json()['attempt_keys']) == task_count
    else:
        assert response.status_code == 409, response.text
        assert response.json()['error_code'] == 'feedback_arm_requires_two_tasks'
        with SessionLocal() as db:
            assert db.scalar(select(func.count()).select_from(AssessmentRunModel)) == 0


@pytest.mark.parametrize('family_task_count, task_count', [(1, 1), (2, 2), (2, 1)])
@pytest.mark.parametrize('patch', [
    {'feedback_condition': 'self_reflection'}, {'condition_assignment': 'randomized'},
    {'feedback_condition': 'ai_feedback'}, {'feedback_condition': 'ai_feedback_chat'},
])
def test_run_policy_patch_checks_selected_tasks_before_any_write(client, admin_headers, family_task_count, task_count, patch):
    from uuid import UUID
    from app.repositories.store import store

    created = create_run(client, admin_headers, family_task_count, task_count)
    assert created.status_code == 201, created.text
    run_id = UUID(created.json()['id'])
    before = store.assessment_runs[run_id]
    refused = task_count == 1 and (patch.get('feedback_condition') == 'self_reflection'
                                  or patch.get('condition_assignment') == 'randomized')
    response = client.patch(f'/v1/assessment-runs/{run_id}', headers=admin_headers,
                            json={'policy': patch, **({'status': 'closed'} if refused else {})})
    if refused:
        assert response.status_code == 409, response.text
        assert response.json()['error_code'] == 'feedback_arm_requires_two_tasks'
        assert store.assessment_runs[run_id] == before
    else:
        assert response.status_code == 200, response.text
        assert response.json()['policy'] == {**created.json()['policy'], **patch}
        assert store.assessment_runs[run_id]['policy'] == response.json()['policy']


@pytest.mark.parametrize('arm', ['self_reflection', 'randomized'])
@pytest.mark.parametrize('patch', [{'policy': {'improvement_bonus': False}}, {'status': 'closed'}])
def test_unrelated_patch_keeps_a_stored_unsupported_arm(client, admin_headers, arm, patch):
    from uuid import UUID
    from app.repositories.store import store

    created = create_run(client, admin_headers, 2, 1)
    assert created.status_code == 201, created.text
    run_id = UUID(created.json()['id'])
    before = store.assessment_runs[run_id]
    stored_policy = {**before['policy'], **arm_policy(arm)}
    store.assessment_runs[run_id] = {**before, 'policy': stored_policy}
    response = client.patch(f'/v1/assessment-runs/{run_id}', headers=admin_headers, json=patch)
    assert response.status_code == 200, response.text
    assert response.json()['policy'] == {**stored_policy, **patch.get('policy', {})}
    assert response.json()['status'] == patch.get('status', before['status'])
