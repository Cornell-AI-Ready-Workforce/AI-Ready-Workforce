import pytest
from retired_rows import MOVES
from scenario_bundle_fixtures import bundle_library, imported, two_attempt_bundle
from test_ws23_scenarios import scenario_library

__all__ = ['bundle_library', 'scenario_library']


@pytest.fixture
def two_task_scenario(client, operator_headers, bundle_library):
    return imported(client, operator_headers, two_attempt_bundle())


def run_policy(run_id):
    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentRunModel

    with SessionLocal() as db:
        policy = db.get(AssessmentRunModel, run_id).policy
    return policy['condition_assignment'], policy['feedback_condition'], policy['improvement_bonus']


@pytest.mark.parametrize('arm,stored,shown', [
    ({'condition_assignment': 'fixed', 'feedback_condition': 'self_reflection'},
     ('fixed', 'self_reflection', False), ('fixed', 'self_reflection')),
    ({'condition_assignment': 'randomized'}, ('randomized', 'ai_feedback', False), ('randomized', None)),
], ids=['fixed-self-reflection', 'randomized'])
def test_assignment_stores_the_chosen_arm_on_the_run_and_lists_it(client, operator_headers, two_task_scenario, arm, stored, shown):
    scenario_library = two_task_scenario
    from test_ws23_organizations import create_org

    org = create_org(client, operator_headers)
    path = f"/v1/operator/organizations/{org['organization_id']}/scenarios"
    response = client.post(path, headers={**operator_headers, 'Idempotency-Key': 'arm'}, json={'scenario_id': scenario_library, **arm})
    assert response.status_code == 201, response.text
    assert run_policy(response.json()['run_id']) == stored
    assert (response.json()['condition_assignment'], response.json()['feedback_condition']) == shown
    listed = client.get(path, headers=operator_headers).json()['items'][0]
    assert (listed['condition_assignment'], listed['feedback_condition']) == shown


@pytest.mark.parametrize('arm', [
    {'condition_assignment': 'randomized', 'feedback_condition': 'ai_feedback'},
    {'condition_assignment': 'fixed', 'feedback_condition': 'no_feedback'},
    {'condition_assignment': 'alternating'},
    {'improvement_bonus': True},
], ids=['randomized-with-arm', 'unknown-arm', 'unknown-assignment', 'extra-field'])
def test_assignment_rejects_an_arm_outside_the_run_vocabulary(client, operator_headers, scenario_library, arm):
    from test_ws23_organizations import create_org

    org = create_org(client, operator_headers)
    response = client.post(f"/v1/operator/organizations/{org['organization_id']}/scenarios",
                           headers={**operator_headers, 'Idempotency-Key': 'bad-arm'}, json={'scenario_id': scenario_library, **arm})
    assert response.status_code == 422, response.text


@pytest.mark.parametrize('protocol,error_code', [
    (MOVES, 'scoring_protocol_retired'),
])
def test_chat_assignment_refuses_a_retired_family(client, operator_headers, scenario_library, protocol, error_code):
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentRunModel
    from app.models.instruments import TaskFamilyModel
    from test_ws23_organizations import create_org

    # One task; a retired protocol refuses first.
    with SessionLocal.begin() as db:
        family = db.get(TaskFamilyModel, scenario_library)
        family.flow_config = {**{k: v for k, v in family.flow_config.items() if k != 'scoring_binding' or protocol == 'steps_v1'}, 'scoring_protocol': protocol}
    org = create_org(client, operator_headers)
    response = client.post(f"/v1/operator/organizations/{org['organization_id']}/scenarios",
                           headers={**operator_headers, 'Idempotency-Key': 'chat'},
                           json={'scenario_id': scenario_library, 'condition_assignment': 'fixed', 'feedback_condition': 'ai_feedback_chat'})
    assert response.status_code == 409, response.text
    assert response.json()['error_code'] == error_code
    with SessionLocal() as db:
        assert db.scalars(select(AssessmentRunModel).where(AssessmentRunModel.organization_id == org['organization_id'])).all() == []


def test_assignment_arm_is_part_of_the_retry_key_and_cannot_change_on_reassignment(client, operator_headers, two_task_scenario):
    scenario_library = two_task_scenario
    from test_ws23_organizations import create_org

    org = create_org(client, operator_headers)
    path = f"/v1/operator/organizations/{org['organization_id']}/scenarios"
    fixed = {'scenario_id': scenario_library, 'condition_assignment': 'fixed', 'feedback_condition': 'self_reflection'}
    first = client.post(path, headers={**operator_headers, 'Idempotency-Key': 'one'}, json=fixed)
    assert first.status_code == 201, first.text
    reused = client.post(path, headers={**operator_headers, 'Idempotency-Key': 'one'}, json={**fixed, 'feedback_condition': 'ai_feedback'})
    assert reused.status_code == 409
    assert reused.json()['error_code'] == 'idempotency_key_reused'

    assert client.delete(f'{path}/{scenario_library}', headers=operator_headers).status_code == 200
    changed = client.post(path, headers={**operator_headers, 'Idempotency-Key': 'two'}, json={'scenario_id': scenario_library})
    assert changed.status_code == 409, changed.text
    assert changed.json()['error_code'] == 'scenario_arm_changed'
    same = client.post(path, headers={**operator_headers, 'Idempotency-Key': 'three'}, json=fixed)
    assert same.status_code == 201, same.text
    assert same.json()['run_id'] == first.json()['run_id']
    assert run_policy(same.json()['run_id']) == ('fixed', 'self_reflection', False)
