import csv
import io
import json
from copy import deepcopy
from uuid import UUID
from zipfile import ZipFile

from sqlalchemy import inspect, select

from app.core.principal_context import PrincipalContext, with_principal
from app.db.session import SessionLocal
from app.models.assessments import AssessmentRunModel, ScenarioAssignmentModel
from app.models.instruments import CaseSpecModel, TaskFamilyModel
from app.models.sessions import SessionModel
from app.services.research_exports import build_raw_research_export
from scenario_bundle_fixtures import bundle_library, imported, push, smoke_bundle, two_attempt_bundle
from test_ws23_employee_links import employee_assignment, upload_employees
from test_ws23_scenarios import scenario_library
from test_ws23_organizations import create_org

__all__ = ['bundle_library', 'employee_assignment', 'scenario_library']


def advance_version(scenario_id):
    with SessionLocal.begin() as db:
        family = db.get(TaskFamilyModel, scenario_id)
        family.version += 1
        case = db.get(CaseSpecModel, family.case_id)
        case.title += str(family.version)
        family.governance_policy = {**family.governance_policy,
                                    'duration_minutes': family.governance_policy['duration_minutes'] + 1}


def stored(model, row_id):
    with SessionLocal() as db:
        row = db.get(model, row_id)
        return deepcopy({column.key: getattr(row, column.key) for column in inspect(model).column_attrs})


def test_new_version_copies_new_content_and_preserves_old_run_session_and_link(
    client, operator_headers, employee_assignment,
):
    org, first = employee_assignment
    tenant_id, scenario_id = org['organization_id'], first['scenario_id']
    base = f'/v1/operator/organizations/{tenant_id}'
    path = base + '/scenarios'
    batch = upload_employees(client, operator_headers, org, scenario_id)
    assert batch.status_code == 201, batch.text
    download = base + f"/employee-uploads/{batch.json()['id']}/links.csv"
    old_links = client.get(download, headers=operator_headers)
    token = next(csv.DictReader(io.StringIO(old_links.text)))['link'].rsplit('/', 1)[1]
    launch = client.post('/v1/assessment-launch', json={'token': token}, headers={'x-aiw-org-slug': org['slug']})
    assert launch.status_code == 201, launch.text
    old_session_id = launch.json()['session_id']
    originals = [(model, row_id, stored(model, row_id)) for model, row_id in (
        (TaskFamilyModel, first['task_family_id']), (AssessmentRunModel, first['run_id']), (SessionModel, old_session_id))]
    assert client.delete(path + '/' + scenario_id, headers=operator_headers).status_code == 200
    advance_version(scenario_id)
    assigned = client.post(path, headers={**operator_headers, 'Idempotency-Key': 'version-two'}, json={
        'scenario_id': scenario_id, 'condition_assignment': 'fixed', 'feedback_condition': 'ai_feedback_chat'})
    assert assigned.status_code == 201, assigned.text
    second = assigned.json()
    assert second['source_version'] == first['source_version'] + 1
    assert second['task_family_id'] != first['task_family_id']
    assert second['run_id'] != first['run_id']
    assert second['feedback_condition'] == 'ai_feedback_chat'
    assert second['total_minutes'] == first['total_minutes'] + 1
    assert second['scenario_name'] != first['scenario_name']
    for model, row_id, original in originals:
        assert stored(model, row_id) == original
    assert client.get(download, headers=operator_headers).content == old_links.content
    resumed = client.post('/v1/assessment-launch', json={'token': token}, headers={'x-aiw-org-slug': org['slug']})
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()['session_id'] == old_session_id
    old_brief = client.get(f'/v1/sessions/{old_session_id}', headers={
        'Authorization': f"Bearer {resumed.json()['access_token']}"})
    assert old_brief.status_code == 200, old_brief.text
    assert old_brief.json()['policy']['cowork_brief']['title'] == first['scenario_name']
    active = client.post(path, headers={**operator_headers, 'Idempotency-Key': 'active'},
                         json={'scenario_id': scenario_id})
    assert (active.status_code, active.json()['error_code']) == (409, 'scenario_already_assigned')
    listed = client.get(path, headers=operator_headers).json()['items']
    assert [row['id'] for row in listed] == [second['id']]
    new_batch = upload_employees(client, operator_headers, org, scenario_id, b'email\nb@acme.example\n', key='new')
    assert new_batch.status_code == 201, new_batch.text
    assert new_batch.json()['run_id'] == second['run_id']
    new_links = client.get(base + f"/employee-uploads/{new_batch.json()['id']}/links.csv", headers=operator_headers)
    new_token = next(csv.DictReader(io.StringIO(new_links.text)))['link'].rsplit('/', 1)[1]
    new_launch = client.post('/v1/assessment-launch', json={'token': new_token}, headers={'x-aiw-org-slug': org['slug']})
    assert new_launch.status_code == 201, new_launch.text
    new_session_id = new_launch.json()['session_id']
    assert stored(SessionModel, new_session_id)['policy']['cowork_brief']['title'] == second['scenario_name']
    dashboard = client.get(base + f'/portal-view/dashboard?group=scn:{scenario_id}', headers=operator_headers)
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()['totals']['invited'] == 2
    assert client.get(path, headers=operator_headers).json()['items'][0]['links_issued'] == 2
    with with_principal(PrincipalContext(tenant_id=tenant_id, user_id='test', actor_type='operator')):
        for run_id, expected in ((first['run_id'], old_session_id), (second['run_id'], new_session_id)):
            with build_raw_research_export(run_id=UUID(run_id), tenant_id=tenant_id) as body:
                with ZipFile(body) as archive:
                    sessions = [json.loads(row) for row in archive.read('records/sessions.jsonl').splitlines()]
                    assert [row['id'] for row in sessions] == [expected]


def test_new_version_reuses_the_latest_removed_copy_on_repeated_reassignment(client, operator_headers, employee_assignment):
    org, first = employee_assignment
    path = f"/v1/operator/organizations/{org['organization_id']}/scenarios"
    scenario_id = first['scenario_id']
    assert client.delete(path + '/' + scenario_id, headers=operator_headers).status_code == 200
    advance_version(scenario_id)
    body = {'scenario_id': scenario_id, 'condition_assignment': 'fixed', 'feedback_condition': 'ai_feedback_chat'}
    second = client.post(path, headers={**operator_headers, 'Idempotency-Key': 'new'}, json=body)
    assert second.status_code == 201, second.text
    for key in ('again', 'twice'):
        assert client.delete(path + '/' + scenario_id, headers=operator_headers).status_code == 200
        restored = client.post(path, headers={**operator_headers, 'Idempotency-Key': key}, json=body)
        assert restored.status_code == 201, restored.text
        for field in ('task_family_id', 'run_id', 'source_version'):
            assert restored.json()[field] == second.json()[field]
        assert restored.json()['run_id'] != first['run_id']
    with SessionLocal() as db:
        rows = db.scalars(select(ScenarioAssignmentModel).where(ScenarioAssignmentModel.tenant_id == org['organization_id'])).all()
        assert len(rows) == 4
        assert sum(row.removed_at is None for row in rows) == 1


def test_dashboard_does_not_hide_historical_tasks_after_a_version_changes_task_count(client, operator_headers, bundle_library):
    scenario_id = imported(client, operator_headers, two_attempt_bundle())
    org = create_org(client, operator_headers)
    base = f"/v1/operator/organizations/{org['organization_id']}"
    path = base + '/scenarios'
    body = {'scenario_id': scenario_id}
    assert client.post(path, headers={**operator_headers, 'Idempotency-Key': 'old'}, json=body).status_code == 201
    assert upload_employees(client, operator_headers, org, scenario_id).status_code == 201
    assert client.delete(path + '/' + scenario_id, headers=operator_headers).status_code == 200
    changed = push(client, operator_headers, scenario_id, smoke_bundle())
    assert changed.status_code == 200, changed.text
    assigned = client.post(path, headers={**operator_headers, 'Idempotency-Key': 'new'}, json=body)
    assert assigned.status_code == 201, assigned.text
    assert assigned.json()['task_count'] == 1
    assert upload_employees(client, operator_headers, org, scenario_id, b'email\nb@acme.example\n', key='new').status_code == 201
    dashboard = client.get(base + f'/portal-view/dashboard?group=scn:{scenario_id}', headers=operator_headers)
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()['totals']['invited'] == 2
    assert dashboard.json()['scenario_task_count'] is None
