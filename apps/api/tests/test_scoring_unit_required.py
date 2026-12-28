"""A family or a fresh snapshot without a scoring unit gets no publication, library write, assignment or new session.

Each path refuses with scoring_unit_required before it writes. Activation is in test_retired_scoring_protocols
(test_activation_refuses_a_family_without_a_scoring_unit). A session frozen without a unit still scores on its
package binding: test_steps_score_job.test_task1_job_serves_levels_and_cards_pinned_to_its_run.
"""

import shutil
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from scripts import aiw_ops  # noqa: F401  (puts aiw_ops_lib on the import path)
from aiw_ops_lib import core
from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel, AssessmentRunModel, ScenarioAssignmentModel
from app.models.instruments import TaskFamilyModel
from app.models.sessions import SessionModel
from app.repositories.runtime import case_repository
from app.services import assessment_runs_assignment as assignment
from app.services import jobs
from app.services.assessment_launch_insert import insert_launch_session
from family_unit import attach_unit
from helpers import (
    FIXTURE_GENERATE,create_candidate_workspace_family, create_frozen_session, create_two_attempt_candidate_workspace_family,
                     create_validated_case, valid_publish_payload)
from retired_rows import MOVES, detail
from scenario_bundle_fixtures import SMOKE, bundle_library, family_row, import_bundle, imported, push, revisions, smoke_bundle
from test_aiw_ops_scenarios import ops
from test_aiw_ops_script import config_dir, keychain
from test_scenario_reassign_checks import _assigned_then_removed, _reassign
from test_ws23_organizations import create_org
from test_ws23_scenarios import scenario_library

__all__ = ['bundle_library', 'config_dir', 'keychain', 'ops', 'scenario_library']

REFUSED = ('scoring_unit_required', 'scoring_unit_required')


def _drop_unit(task_family_id) -> None:
    # The family keeps its binding; only the unit goes ({} is no unit).
    with SessionLocal.begin() as db:
        db.get(TaskFamilyModel, str(task_family_id)).scoring_config = {}


def _count(model, *where) -> int:
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(model).where(*where))


def _refused(response, status_code=409) -> None:
    assert response.status_code == status_code, response.text
    assert (response.json()['error_code'], response.json()['detail']) == REFUSED


def test_validate_and_publication_refuse_a_bound_family_without_a_unit(client, admin_headers):
    case = create_validated_case(client, headers=admin_headers, json={
        'title': 'Scenario', 'scenario': 'Analyze KPI changes.', 'artifacts': [], 'metrics': [],
        'allowed_tools': ['copilot'], 'simulator_block_ids': ['analysis_core'], 'simulator_tool_ids': ['copilot']})
    job = client.post(f"/v1/cases/{case.json()['id']}/generate", headers={**admin_headers, 'Idempotency-Key': 'unit'}, json=FIXTURE_GENERATE)
    jobs.process_jobs_until_empty()
    family_id = client.get(f"/v1/jobs/{job.json()['job_id']}/result",
                           headers=admin_headers).json()['result']['task_family']['id']
    review = client.post(f'/v1/task-families/{family_id}/review', headers=admin_headers,
                         json={'decision': 'approve', 'review_note': 'ready'})
    assert review.status_code == 200, review.text
    attach_unit(family_id)
    _drop_unit(family_id)
    validate = f'/v1/task-families/{family_id}/data-pack/validate'
    publish = f'/v1/task-families/{family_id}/publish'

    report = client.post(validate, headers=admin_headers)
    refused = client.post(publish, headers=admin_headers, json=valid_publish_payload())

    assert (report.status_code, report.json()['valid'], report.json()['error']) == (200, False, 'scoring_unit_required')
    _refused(refused)
    assert case_repository.get_task_family(family_id).status == 'approved'
    # The same family with its unit validates and publishes.
    attach_unit(family_id)
    assert client.post(validate, headers=admin_headers).json()['valid'] is True
    assert client.post(publish, headers=admin_headers, json=valid_publish_payload()).status_code == 200


@pytest.mark.usefixtures('bundle_library')
def test_bundle_import_and_push_refuse_a_bundle_without_a_unit(client, operator_headers):
    bundle = smoke_bundle()
    del bundle['scoring']
    for dry_run in (True, False):
        _refused(import_bundle(client, operator_headers, bundle, dry_run=dry_run), 422)
    scenario_id = imported(client, operator_headers, key='import-2')
    for dry_run in (True, False):
        _refused(push(client, operator_headers, scenario_id, bundle, dry_run=dry_run), 422)
    assert family_row(scenario_id).version == 1
    assert len(revisions(scenario_id)) == 1


def test_the_offline_check_refuses_a_folder_without_a_unit(ops, tmp_path):
    folder = tmp_path / 'pack'
    shutil.copytree(SMOKE, folder)
    shutil.rmtree(folder / 'scoring')

    status, _, error = ops('scenarios', 'check', folder)

    assert status == core.INPUT, error
    assert (error['status'], error['error_code']) == (422, 'scoring_unit_required')


def test_assignment_refuses_a_library_family_without_a_unit_and_copies_nothing(client, operator_headers, scenario_library):
    _drop_unit(scenario_library)
    tenant_id = create_org(client, operator_headers)['organization_id']

    response = client.post(f'/v1/operator/organizations/{tenant_id}/scenarios',
                           headers={**operator_headers, 'Idempotency-Key': 'one'}, json={'scenario_id': scenario_library})

    _refused(response)
    for column in (ScenarioAssignmentModel.tenant_id, AssessmentRunModel.organization_id, TaskFamilyModel.tenant_id):
        assert _count(column.class_, column == tenant_id) == 0


def test_reassignment_refuses_a_reused_copy_without_a_unit(client, operator_headers, scenario_library):
    tenant_id, path, local_id = _assigned_then_removed(client, operator_headers, scenario_library)
    _drop_unit(local_id)

    body = _reassign(client, operator_headers, scenario_library, path, tenant_id)

    assert (body['error_code'], body['detail']) == REFUSED


def test_launch_and_staff_session_creation_refuse_a_family_without_a_unit(client, admin_headers, monkeypatch):
    draws = []
    monkeypatch.setattr(assignment.secrets, 'choice', lambda options: draws.append(options) or options[0])
    family = create_two_attempt_candidate_workspace_family()
    # A two-task randomized run draws a condition at launch (L550); a refused launch draws none.
    run = client.post('/v1/assessment-runs', headers=admin_headers,
                      json={'title': 'No unit', 'task_family_id': str(family.id)}).json()
    participant = client.post(f"/v1/assessment-runs/{run['id']}/participants", headers=admin_headers,
                              json={'participant_label': 'No unit', 'participant_email': 'no-unit@example.test'})
    _drop_unit(family.id)

    launched = client.post('/v1/assessment-launch',
                           json={'token': participant.json()['start_url'].split('token=', 1)[1]})
    created = client.post('/v1/sessions', headers=admin_headers,
                          json={'task_family_id': str(family.id), 'candidate_id': 'no-unit-candidate'})

    _refused(launched)
    _refused(created)
    assert draws == []
    assert _count(SessionModel) == 0


def test_preview_refuses_a_family_without_a_unit_before_its_participant_row(client, admin_headers):
    family = create_candidate_workspace_family()
    _drop_unit(family.id)

    response = client.post(f'/v1/task-families/{family.id}/preview-session', headers=admin_headers)

    _refused(response)
    assert _count(AssessmentParticipantModel) == 0
    assert _count(SessionModel) == 0


@pytest.mark.parametrize('unit', [False, True], ids=['without-unit', 'with-unit'])
def test_preview_refuses_a_retired_family_in_launch_order_before_its_participant_row(client, admin_headers, unit):
    family = create_candidate_workspace_family()
    family.flow_config.scoring_protocol, family.flow_config.scoring_binding = MOVES, None
    case_repository.save_task_family(family)
    if not unit:
        _drop_unit(family.id)

    response = client.post(f'/v1/task-families/{family.id}/preview-session', headers=admin_headers)

    # Launch and publication name the retired protocol first, with or without a unit.
    assert response.status_code == 409, response.text
    assert (response.json()['error_code'], response.json()['detail']) == (
        'scoring_protocol_retired', detail(MOVES))
    assert _count(AssessmentParticipantModel) == 0
    assert _count(SessionModel) == 0


def test_insert_refuses_a_fresh_snapshot_without_a_unit():
    # The family keeps the binding it was frozen with, so only the unit differs.
    frozen = create_frozen_session(unit=False)
    fresh = frozen.model_copy(update={'id': uuid4()})
    with pytest.raises(HTTPException) as refused:
        insert_launch_session(fresh)
    assert (refused.value.status_code, refused.value.detail) == (409, 'scoring_unit_required')
    unit = {**fresh.instrument_snapshot, 'scoring_unit': {'version_label': 'test_v1'}}
    insert_launch_session(fresh.model_copy(update={'instrument_snapshot': unit}))
    assert _count(SessionModel, SessionModel.id == str(fresh.id)) == 1
