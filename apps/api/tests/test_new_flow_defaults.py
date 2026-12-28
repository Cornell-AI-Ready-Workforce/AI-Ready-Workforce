from uuid import UUID

import pytest

from app.db.session import SessionLocal
from app.models.instruments import TaskFamilyModel
from app.models.jobs import JobRunModel
from app.repositories.runtime import case_repository, session_repository
from app.schemas.intake import IntakeDraftTaskFamilyRequest
from app.schemas.task_families import NewTaskFamilyFlowConfig, TaskFamilyActivationRequest
from helpers import create_two_attempt_candidate_workspace_family
from scenario_bundle_fixtures import BUNDLES, bundle_library, family_row, imported, push, two_attempt_bundle
from generated_family import AUTHORED_DRAFT, _intake_payload

__all__ = ['bundle_library']


@pytest.mark.parametrize('explicit', [None, True])
def test_new_bundle_import_and_push_single_attempt_default(client, admin_headers, operator_headers, bundle_library, explicit):
    bundle = two_attempt_bundle()
    flow = bundle['manifest']['flow_config']
    flow.pop('allow_single_attempt', None)
    if explicit is not None:
        flow['allow_single_attempt'] = explicit
    scenario_id = imported(client, operator_headers, bundle)
    assert family_row(scenario_id).flow_config['allow_single_attempt'] is (explicit is True)
    subset = client.post('/v1/assessment-runs', headers=admin_headers, json={
        'title': 'New subset', 'task_family_id': scenario_id, 'attempt_keys': ['attempt_1'],
        'policy': {'condition_assignment': 'fixed', 'feedback_condition': 'ai_feedback'}})
    assert subset.status_code == (201 if explicit else 400), subset.text
    if explicit is None:
        flow['allow_single_attempt'] = True
        response = push(client, operator_headers, scenario_id, bundle)
        assert response.status_code == 200, response.text
        del flow['allow_single_attempt']
        response = push(client, operator_headers, scenario_id, bundle, expected_version=2)
        assert response.status_code == 200, response.text
        assert family_row(scenario_id).flow_config['allow_single_attempt'] is False


@pytest.mark.parametrize('explicit', [None, True])
def test_authoring_requests_use_the_new_flow_default(explicit):
    flow = two_attempt_bundle()['manifest']['flow_config']
    flow.pop('allow_single_attempt', None)
    if explicit is not None:
        flow['allow_single_attempt'] = explicit
    assert NewTaskFamilyFlowConfig.model_validate(flow).allow_single_attempt is (explicit is True)
    assert IntakeDraftTaskFamilyRequest(**AUTHORED_DRAFT, flow_config=flow).flow_config.allow_single_attempt is (explicit is True)
    activation = TaskFamilyActivationRequest(variant_count=1, authored_content={}, source_packs={},
                                            flow_config=flow, review_note='test')
    assert activation.flow_config.allow_single_attempt is (explicit is True)


def test_authoring_create_without_flow_records_false(client, admin_headers):
    pack = client.post('/v1/business-context/packs', headers=admin_headers, json=_intake_payload())
    assert pack.status_code == 201, pack.text
    accepted = client.post(f"/v1/business-context/packs/{pack.json()['id']}/draft-task-family",
                          headers={**admin_headers, 'Idempotency-Key': 'default-flow'}, json=AUTHORED_DRAFT)
    assert accepted.status_code == 202, accepted.text
    with SessionLocal() as db:
        job = db.get(JobRunModel, accepted.json()['job_id'])
        assert job.request_payload['flow_config']['allow_single_attempt'] is False


def test_stored_flow_without_key_keeps_first_attempt_subset_and_frozen_session(client, admin_headers):
    family = create_two_attempt_candidate_workspace_family()
    with SessionLocal.begin() as db:
        row = db.get(TaskFamilyModel, str(family.id))
        row.flow_config = {key: value for key, value in row.flow_config.items() if key != 'allow_single_attempt'}
    stored = case_repository.get_task_family(family.id)
    assert stored.flow_config.allow_single_attempt is True
    content = case_repository.get_family_content(family.id, tenant_id='tenant_a')
    assert content.family.flow_config.allow_single_attempt is True
    run = client.post('/v1/assessment-runs', headers=admin_headers, json={
        'title': 'Stored subset', 'task_family_id': str(family.id), 'attempt_keys': ['attempt_1'],
        'policy': {'condition_assignment': 'fixed', 'feedback_condition': 'ai_feedback'}})
    assert run.status_code == 201, run.text
    participant = client.post(f"/v1/assessment-runs/{run.json()['id']}/participants", headers=admin_headers,
                              json={'participant_label': 'stored', 'participant_email': 'stored@example.test'})
    assert participant.status_code == 201, participant.text
    launched = client.post('/v1/assessment-launch', json={
        'token': participant.json()['start_url'].split('token=', 1)[1]})
    assert launched.status_code == 201, launched.text
    session = session_repository.get_session(UUID(launched.json()['session_id']))
    assert session.policy['attempt_role'] == 'single'
    assert session.instrument_snapshot['flow_config']['allow_single_attempt'] is True


def test_reverting_a_new_bundle_does_not_enable_single_attempt(client, operator_headers, bundle_library):
    bundle = two_attempt_bundle()
    bundle['manifest']['flow_config'].pop('allow_single_attempt', None)
    scenario_id = imported(client, operator_headers, bundle)
    assert family_row(scenario_id).flow_config['allow_single_attempt'] is False
    bundle['manifest']['flow_config']['allow_single_attempt'] = True
    assert push(client, operator_headers, scenario_id, bundle).status_code == 200
    reverted = client.post(f'{BUNDLES}/{scenario_id}/revert', headers=operator_headers,
                           json={'expected_version': 2, 'version': 1})
    assert reverted.status_code == 200, reverted.text
    assert family_row(scenario_id).flow_config['allow_single_attempt'] is False
