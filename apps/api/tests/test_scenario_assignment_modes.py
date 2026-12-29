"""Assignment modes preserve old instruments while advancing a stable run."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.assessments import AssessmentRunModel, ScenarioAssignmentModel
from app.models.events import AuditLogModel
from app.models.instruments import TaskFamilyModel
from scenario_bundle_fixtures import bundle_library, imported, push, two_attempt_bundle
from test_scenario_bundle_push import _changed
from test_scenario_version_reassignment import stored
from test_ws23_employee_links import upload_employees
from test_ws23_organizations import create_org

__all__ = ['bundle_library']


def assign(client, headers, org, scenario, *, mode='follow_latest', key='assign'):
    return client.post(f"/v1/operator/organizations/{org['organization_id']}/scenarios",
        headers={**headers, 'Idempotency-Key': key}, json={'scenario_id': scenario, 'mode': mode})


def test_mode_is_idempotency_content(client, operator_headers, bundle_library):
    scenario = imported(client, operator_headers)
    org = create_org(client, operator_headers)
    first = assign(client, operator_headers, org, scenario)
    assert first.status_code == 201, first.text
    assert first.json()['mode'] == 'follow_latest'
    assert assign(client, operator_headers, org, scenario).json()['id'] == first.json()['id']
    refused = assign(client, operator_headers, org, scenario, mode='pinned')
    assert (refused.status_code, refused.json()['error_code']) == (409, 'idempotency_key_reused')


def test_push_moves_follow_latest_only_and_dry_run_writes_nothing(client, operator_headers, bundle_library):
    from app.models.assessments import ScenarioCopyModel

    scenario = imported(client, operator_headers)
    org = create_org(client, operator_headers)
    first = assign(client, operator_headers, org, scenario).json()
    pinned_org = create_org(client, operator_headers, slug='pinned')
    pinned = assign(client, operator_headers, pinned_org, scenario, mode='pinned').json()
    frozen = [(model, row_id, stored(model, row_id)) for model, row_id in (
        (TaskFamilyModel, first['task_family_id']), (TaskFamilyModel, pinned['task_family_id']),
        (AssessmentRunModel, pinned['run_id']), (ScenarioAssignmentModel, pinned['id']))]

    def tables():
        with SessionLocal() as db:
            return {table.name: deepcopy([dict(row) for row in db.execute(select(table)).mappings()])
                    for table in (TaskFamilyModel.__table__, AssessmentRunModel.__table__,
                                  ScenarioAssignmentModel.__table__, ScenarioCopyModel.__table__, AuditLogModel.__table__)}

    before = tables()
    dry = push(client, operator_headers, scenario, _changed(), dry_run=True)
    assert dry.status_code == 200, dry.text
    plan = [{'organization_id': org['organization_id'], 'organization_slug': org['slug'],
             'assignment_id': first['id'], 'run_id': first['run_id'], 'from_version': 1, 'to_version': 2}]
    assert dry.json()['follow_latest'] == plan
    assert tables() == before
    applied = push(client, operator_headers, scenario, _changed())
    assert applied.status_code == 200, applied.text
    assert applied.json()['follow_latest'] == plan
    current = stored(ScenarioAssignmentModel, first['id'])
    assert current['source_version'] == 2 and current['task_family_id'] != first['task_family_id']
    assert current['run_id'] == first['run_id']
    assert stored(AssessmentRunModel, first['run_id'])['task_family_id'] == current['task_family_id']
    with SessionLocal() as db:
        copies = db.scalars(select(ScenarioCopyModel).where(ScenarioCopyModel.tenant_id == org['organization_id'])).all()
        assert sorted((row.source_version, row.family_version) for row in copies) == [(1, 1), (2, 2)]
        audit = db.scalar(select(AuditLogModel).where(AuditLogModel.tenant_id == org['organization_id'],
            AuditLogModel.action == 'scenario_follow_latest_sync'))
        assert audit is not None
    for model, row_id, original in frozen:
        assert stored(model, row_id) == original
    unchanged = push(client, operator_headers, scenario, _changed(), expected_version=2)
    assert unchanged.json()['follow_latest'] == []
    reverted = client.post(f'/v1/operator/scenario-library/scenarios/{scenario}/revert', headers=operator_headers,
                          json={'version': 1, 'expected_version': 2})
    assert reverted.status_code == 200, reverted.text
    assert reverted.json()['follow_latest'][0]['to_version'] == 3
    assert stored(ScenarioAssignmentModel, first['id'])['source_version'] == 3


def _renamed(name='New name'):
    bundle = _changed()
    bundle['manifest']['name'] = name
    return bundle


@pytest.mark.parametrize('custom_title', [None, 'Spring cohort'])
@pytest.mark.parametrize('reassign', [False, True])
def test_library_rename_reaches_the_assignment_and_an_uncustomized_run(
        client, operator_headers, bundle_library, custom_title, reassign):
    scenario = imported(client, operator_headers)
    org = create_org(client, operator_headers)
    first = assign(client, operator_headers, org, scenario).json()
    old_name = first['scenario_name']
    if custom_title:
        with SessionLocal.begin() as db:
            db.get(AssessmentRunModel, first['run_id']).title = custom_title
    path = f"/v1/operator/organizations/{org['organization_id']}/scenarios"
    if reassign:
        assert client.delete(f'{path}/{scenario}', headers=operator_headers).status_code == 200
    response = push(client, operator_headers, scenario, _renamed())
    assert response.status_code == 200, response.text
    if reassign:
        assert assign(client, operator_headers, org, scenario, key='reassign').status_code == 201
        assert stored(ScenarioAssignmentModel, first['id'])['scenario_name'] == old_name
    names = [item['scenario_name'] for item in client.get(path, headers=operator_headers).json()['items']]
    assert old_name != 'New name' and names == ['New name']
    assert stored(AssessmentRunModel, first['run_id'])['title'] == (custom_title or 'New name')


def test_reassignment_at_the_same_version_corrects_a_stale_name_and_run_title(client, operator_headers, bundle_library):
    scenario = imported(client, operator_headers)
    org = create_org(client, operator_headers)
    first = assign(client, operator_headers, org, scenario).json()
    with SessionLocal.begin() as db:
        db.get(ScenarioAssignmentModel, first['id']).scenario_name = 'Old name'
        db.get(AssessmentRunModel, first['run_id']).title = 'Old name'
    path = f"/v1/operator/organizations/{org['organization_id']}/scenarios/{scenario}"
    assert client.delete(path, headers=operator_headers).status_code == 200
    second = assign(client, operator_headers, org, scenario, key='reassign').json()
    assert (second['run_id'], second['scenario_name']) == (first['run_id'], first['scenario_name'])
    assert stored(AssessmentRunModel, first['run_id'])['title'] == first['scenario_name']


def test_upload_keeps_the_name_that_a_push_commits_before_the_run_lock(client, operator_headers, bundle_library):
    from sqlalchemy import event
    from app.db.session import engine

    scenario = imported(client, operator_headers)
    org = create_org(client, operator_headers)
    first = assign(client, operator_headers, org, scenario).json()
    renamed = []

    def rename(_connection, _cursor, statement, _parameters, _context, _executemany):
        if renamed or 'FROM assessment_runs' not in statement or 'FOR UPDATE' not in statement:
            return
        renamed.append(True)
        with SessionLocal.begin() as db:
            db.get(ScenarioAssignmentModel, first['id']).scenario_name = 'New name'

    event.listen(engine, 'before_cursor_execute', rename)
    try:
        batch = upload_employees(client, operator_headers, org, scenario)
    finally:
        event.remove(engine, 'before_cursor_execute', rename)
    assert batch.status_code == 201, batch.text
    assert renamed and batch.json()['scenario_name'] == 'New name'


def test_attempt_change_rolls_back_library_and_copy(client, operator_headers, bundle_library):
    scenario = imported(client, operator_headers)
    org = create_org(client, operator_headers)
    first = assign(client, operator_headers, org, scenario).json()
    before = stored(TaskFamilyModel, scenario), stored(ScenarioAssignmentModel, first['id'])
    response = push(client, operator_headers, scenario, two_attempt_bundle())
    assert (response.status_code, response.json()['error_code']) == (409, 'follow_latest_attempts_changed'), response.text
    assert org['slug'] in response.json()['detail'] and first['run_id'] in response.json()['detail']
    assert (stored(TaskFamilyModel, scenario), stored(ScenarioAssignmentModel, first['id'])) == before


def test_reassignment_moves_old_run_to_latest_copy(client, operator_headers, bundle_library):
    scenario = imported(client, operator_headers)
    org = create_org(client, operator_headers)
    first = assign(client, operator_headers, org, scenario).json()
    path = f"/v1/operator/organizations/{org['organization_id']}/scenarios/{scenario}"
    assert client.delete(path, headers=operator_headers).status_code == 200
    assert push(client, operator_headers, scenario, _changed()).status_code == 200
    second = assign(client, operator_headers, org, scenario, key='reassign')
    assert second.status_code == 201, second.text
    assert second.json()['run_id'] == first['run_id']
    assert second.json()['source_version'] == 2
    assert second.json()['task_family_id'] != first['task_family_id']
    assert stored(AssessmentRunModel, first['run_id'])['task_family_id'] == second.json()['task_family_id']


@pytest.mark.parametrize('tier', ['dedicated', 'isolated_data'])
def test_push_lists_nonshared_follow_latest_assignments_as_skipped(client, operator_headers, bundle_library, tier):
    from app.models.organizations import TenantConfigModel
    scenario = imported(client, operator_headers)
    org = create_org(client, operator_headers)
    first = assign(client, operator_headers, org, scenario).json()
    before = stored(ScenarioAssignmentModel, first['id']), stored(AssessmentRunModel, first['run_id'])
    with SessionLocal.begin() as db:
        db.get(TenantConfigModel, org['organization_id']).isolation_tier = tier
    expected = [{'organization_id': org['organization_id'], 'organization_slug': org['slug'],
        'assignment_id': first['id'], 'run_id': first['run_id'], 'from_version': 1, 'to_version': 2,
        'reason': 'organization_not_shared', 'isolation_tier': tier}]
    for dry_run in (True, False):
        response = push(client, operator_headers, scenario, _changed(), dry_run=dry_run)
        assert response.status_code == 200, response.text
        assert response.json()['follow_latest'] == []
        assert response.json()['follow_latest_skipped'] == expected
        assert (stored(ScenarioAssignmentModel, first['id']), stored(AssessmentRunModel, first['run_id'])) == before


def test_push_preserves_the_original_database_error(client, operator_headers, bundle_library, monkeypatch):
    from uuid import UUID
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError
    from app.repositories.family_content import load_family_content
    from app.repositories.store import store
    from app.services import scenario_follow_latest
    scenario = imported(client, operator_headers)
    org = create_org(client, operator_headers)
    assign(client, operator_headers, org, scenario)
    def fail(db, *args):
        db.execute(text('SELECT 1 / 0'))
    monkeypatch.setattr(scenario_follow_latest, '_copy_content', fail)
    with pytest.raises(DBAPIError, match='division by zero'), SessionLocal.begin() as db:
        content = load_family_content(store, db, UUID(scenario), tenant_id=bundle_library)
        built = SimpleNamespace(family=content.family, case=content.case, packs=content.packs,
            rubric=SimpleNamespace(id=content.family.rubric_id), rubric_payload=content.rubrics[content.family.rubric_id])
        scenario_follow_latest.sync_follow_latest(db, built, library_id=bundle_library, actor='operator', dry_run=False)
