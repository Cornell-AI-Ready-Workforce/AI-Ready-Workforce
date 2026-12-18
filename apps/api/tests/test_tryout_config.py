"""Platform tryout resolves a server-owned organization entry."""
import pytest
from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.organizations import OrganizationModel
from retired_rows import RETIRED, detail, label, plant_family_protocol
from scenario_bundle_fixtures import bundle_library, imported
from test_ws23_organizations import create_org

__all__ = ['bundle_library']


@pytest.mark.parametrize('reassign', [False, True])
def test_tryout_assignment_plan_takes_only_read_locks(client, operator_headers, bundle_library, monkeypatch, reassign):
    from sqlalchemy import event
    from app.db.session import engine
    from scenario_bundle_fixtures import push
    from test_scenario_bundle_push import _changed
    org = create_org(client, operator_headers, slug='tryout')
    monkeypatch.setattr(get_settings(), 'open_entry_org_slug', 'tryout')
    scenario = imported(client, operator_headers)
    body = {'scenario_id': scenario}
    if reassign:
        assert client.post('/v1/operator/tryout', headers=operator_headers, json=body).status_code == 200
        path = f"/v1/operator/organizations/{org['organization_id']}/scenarios/{scenario}"
        assert client.delete(path, headers=operator_headers).status_code == 200
        assert push(client, operator_headers, scenario, _changed()).status_code == 200
    locks = []
    def capture(conn, cursor, statement, parameters, context, executemany):
        if 'FOR UPDATE' in statement or 'FOR SHARE' in statement:
            locks.append(statement)
    event.listen(engine, 'before_cursor_execute', capture)
    try:
        response = client.post('/v1/operator/tryout', headers=operator_headers, json={**body, 'dry_run': True})
    finally:
        event.remove(engine, 'before_cursor_execute', capture)
    assert response.status_code == 200, response.text
    assert locks and all('FOR UPDATE' not in statement for statement in locks)


def test_tryout_set_plan_apply_repeat_and_platform_resolution(client, operator_headers, bundle_library, monkeypatch):
    org = create_org(client, operator_headers, slug='tryout')
    monkeypatch.setattr(get_settings(), 'open_entry_org_slug', 'tryout')
    scenario = imported(client, operator_headers)
    body = {'scenario_id': scenario, 'feedback_condition': 'ai_feedback_chat'}
    plan = client.post('/v1/operator/tryout', headers=operator_headers, json={**body, 'dry_run': True})
    assert plan.status_code == 200, plan.text
    assert plan.json()['run_id'] is None
    assert client.get(f"/v1/operator/organizations/{org['organization_id']}/scenarios", headers=operator_headers).json()['items'] == []
    applied = client.post('/v1/operator/tryout', headers=operator_headers, json=body)
    assert applied.status_code == 200, applied.text
    assert applied.json()['mode'] == 'follow_latest'
    again = client.post('/v1/operator/tryout', headers=operator_headers, json=body)
    assert again.json() == applied.json()
    shown = client.get('/v1/operator/tryout', headers=operator_headers)
    assert shown.json()['run_id'] == applied.json()['run_id']
    entered = client.post('/v1/assessment-open-entry', json={'visitor_id': '7f3b9921-179a-4b38-ab38-8bba067d7e4f'})
    assert entered.status_code == 201, entered.text
    with SessionLocal() as db:
        assert db.get(OrganizationModel, org['organization_id']).open_entry_run_id == applied.json()['run_id']


def test_platform_tryout_missing_org_and_entry_fail_explicitly(client, operator_headers, monkeypatch):
    monkeypatch.setattr(get_settings(), 'open_entry_org_slug', 'tryout')
    visitor = {'visitor_id': '7f3b9921-179a-4b38-ab38-8bba067d7e4f'}
    assert client.post('/v1/assessment-open-entry', json=visitor).status_code == 503
    create_org(client, operator_headers, slug='tryout')
    assert client.post('/v1/assessment-open-entry', json=visitor).status_code == 503


def test_tryout_plan_uses_reassignment_arm_checks(client, operator_headers, bundle_library, monkeypatch):
    org = create_org(client, operator_headers, slug='tryout')
    monkeypatch.setattr(get_settings(), 'open_entry_org_slug', 'tryout')
    scenario = imported(client, operator_headers)
    path = f"/v1/operator/organizations/{org['organization_id']}/scenarios"
    assigned = client.post(path, headers={**operator_headers, 'Idempotency-Key': 'original'},
        json={'scenario_id': scenario, 'feedback_condition': 'ai_feedback'})
    assert assigned.status_code == 201, assigned.text
    assert client.delete(path + '/' + scenario, headers=operator_headers).status_code == 200
    for dry_run in (True, False):
        response = client.post('/v1/operator/tryout', headers=operator_headers,
            json={'scenario_id': scenario, 'feedback_condition': 'ai_feedback_chat', 'dry_run': dry_run})
        assert (response.status_code, response.json().get('error_code')) == (409, 'scenario_arm_changed'), response.text


@pytest.mark.parametrize('mode,feedback', [('pinned', 'ai_feedback_chat'), ('follow_latest', 'ai_feedback')])
def test_tryout_keeps_refusing_incompatible_active_assignments(client, operator_headers, bundle_library, monkeypatch, mode, feedback):
    org = create_org(client, operator_headers, slug='tryout')
    monkeypatch.setattr(get_settings(), 'open_entry_org_slug', 'tryout')
    scenario = imported(client, operator_headers)
    assigned = client.post(f"/v1/operator/organizations/{org['organization_id']}/scenarios",
        headers={**operator_headers, 'Idempotency-Key': 'original'},
        json={'scenario_id': scenario, 'mode': mode, 'feedback_condition': feedback})
    assert assigned.status_code == 201, assigned.text
    for dry_run in (True, False):
        response = client.post('/v1/operator/tryout', headers=operator_headers,
            json={'scenario_id': scenario, 'dry_run': dry_run})
        assert response.status_code == 409, response.text
    with SessionLocal() as db:
        assert db.get(OrganizationModel, org['organization_id']).open_entry_run_id is None


def test_concurrent_identical_tryout_sets_reuse_one_assignment(client, operator_headers, bundle_library, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    create_org(client, operator_headers, slug='tryout')
    monkeypatch.setattr(get_settings(), 'open_entry_org_slug', 'tryout')
    scenario = imported(client, operator_headers)
    reached = Barrier(2)
    def request():
        reached.wait(timeout=20)
        return client.post('/v1/operator/tryout', headers=operator_headers, json={'scenario_id': scenario})
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: request(), range(2)))
    assert [row.status_code for row in results] == [200, 200], [row.text for row in results]
    assert results[0].json()['run_id'] == results[1].json()['run_id']


@pytest.mark.parametrize('fail_entry', [False, True])
def test_tryout_locks_entry_through_assignment_and_commits_atomically(client, operator_headers, bundle_library, monkeypatch, fail_entry):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from fastapi import HTTPException
    from sqlalchemy import select
    from sqlalchemy.exc import OperationalError
    from app.models.assessments import ScenarioAssignmentModel
    from app.services import tryout
    org = create_org(client, operator_headers, slug='tryout')
    monkeypatch.setattr(get_settings(), 'open_entry_org_slug', 'tryout')
    scenario = imported(client, operator_headers)
    assigned, release = Event(), Event()
    original = tryout.assign_scenario
    def pause_before_entry(*args, **kwargs):
        result = original(*args, **kwargs)
        assigned.set()
        assert release.wait(timeout=30)
        if fail_entry:
            raise HTTPException(503, 'Injected entry failure')
        return result
    monkeypatch.setattr(tryout, 'assign_scenario', pause_before_entry)
    with ThreadPoolExecutor(1) as pool:
        response = pool.submit(client.post, '/v1/operator/tryout', headers=operator_headers, json={'scenario_id': scenario})
        try:
            assert assigned.wait(timeout=20)
            with SessionLocal() as db:
                assert db.get(OrganizationModel, org['organization_id']).open_entry_run_id is None
                assert db.scalar(select(ScenarioAssignmentModel.id).where(ScenarioAssignmentModel.tenant_id == org['organization_id'])) is None
                with pytest.raises(OperationalError) as locked, db.begin_nested():
                    db.scalar(select(OrganizationModel).where(OrganizationModel.id == org['organization_id']).with_for_update(nowait=True))
                assert locked.value.orig.sqlstate == '55P03'
        finally:
            release.set()
        result = response.result(timeout=20)
    assert result.status_code == (503 if fail_entry else 200), result.text
    with SessionLocal() as db:
        assignment = db.scalar(select(ScenarioAssignmentModel).where(ScenarioAssignmentModel.tenant_id == org['organization_id']))
        entry = db.get(OrganizationModel, org['organization_id']).open_entry_run_id
        if fail_entry:
            assert assignment is None and entry is None
        else:
            assert assignment.run_id == entry == result.json()['run_id']


def _tryout_on_a_retired_family(client, operator_headers, monkeypatch, protocol):
    from sqlalchemy import select
    from app.models.assessments import ScenarioAssignmentModel
    org = create_org(client, operator_headers, slug='tryout')
    monkeypatch.setattr(get_settings(), 'open_entry_org_slug', 'tryout')
    scenario = imported(client, operator_headers)
    applied = client.post('/v1/operator/tryout', headers=operator_headers, json={'scenario_id': scenario})
    assert applied.status_code == 200, applied.text
    with SessionLocal.begin() as db:
        family_id = db.scalar(select(ScenarioAssignmentModel.task_family_id).where(
            ScenarioAssignmentModel.run_id == applied.json()['run_id']))
    plant_family_protocol(family_id, protocol=protocol)
    return org, scenario


def _refused(response, protocol):
    assert response.status_code == 409, response.text
    assert (response.json()['error_code'], response.json()['detail']) == (
        'scoring_protocol_retired', detail(protocol, dump=True))


@pytest.mark.parametrize('protocol', RETIRED, ids=label)
def test_tryout_show_refuses_an_assignment_on_a_retired_protocol(
        client, operator_headers, bundle_library, monkeypatch, protocol):
    _tryout_on_a_retired_family(client, operator_headers, monkeypatch, protocol)
    _refused(client.get('/v1/operator/tryout', headers=operator_headers), protocol)
    entries = '/v1/operator/tryout/entries'
    _refused(client.get(entries, headers=operator_headers), protocol)
    _refused(client.delete(entries + '/recovery-day', headers=operator_headers), protocol)


@pytest.mark.parametrize('protocol', RETIRED, ids=label)
def test_tryout_set_refuses_an_existing_assignment_on_a_retired_protocol_before_any_write(
        client, operator_headers, bundle_library, monkeypatch, protocol):
    from sqlalchemy import func, select
    from app.models.events import PlatformOperatorAuditLogModel
    org, scenario = _tryout_on_a_retired_family(client, operator_headers, monkeypatch, protocol)
    with SessionLocal.begin() as db:
        db.get(OrganizationModel, org['organization_id']).open_entry_run_id = None
    with SessionLocal() as db:
        audits = db.scalar(select(func.count()).select_from(PlatformOperatorAuditLogModel))
    for dry_run in (True, False):
        _refused(client.post('/v1/operator/tryout', headers=operator_headers,
                             json={'scenario_id': scenario, 'dry_run': dry_run}), protocol)
    with SessionLocal() as db:
        assert db.get(OrganizationModel, org['organization_id']).open_entry_run_id is None
        assert db.scalar(select(func.count()).select_from(PlatformOperatorAuditLogModel)) == audits
