"""Runtime-role integration probe for assignment modes; invoked by the tenancy suite."""
from contextlib import contextmanager
import io
import json
from uuid import UUID, uuid4
from zipfile import ZipFile
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from app.main import app
from app.core.principal_context import PrincipalContext, with_principal
from app.db.session import SessionLocal
from app.models.assessments import AssessmentRunModel, AssessmentParticipantModel, ScenarioAssignmentModel, ScenarioCopyModel
from app.models.instruments import TaskFamilyModel, CaseSpecModel, SourcePackModel
from app.models.sessions import SessionModel
from app.models.organizations import TenantConfigModel
from app.models.events import AuditLogModel
from app.repositories.store import store
from app.repositories.runtime import session_repository
from app.services.assessment_runs_lifecycle import create_assessment_participant
from app.services.assessment_runs_attempts import _ensure_next_assessment_attempt
from app.services.research_exports import build_raw_research_export, build_derived_research_export
from scenario_bundle_fixtures import BUNDLES, two_attempt_bundle
from session_fixture_writes import save_session_in_status
from steps_served import serve_steps
from test_ws23_organizations import create_org
from tests_tenancy_postgres.staff_identity import provisioned_access_token


client = TestClient(app)
r = client.post('/v1/auth/operator-token', json={'email': 'operator@cornell.edu', 'password': 'operator-password-test'})
assert r.status_code == 201, r.text
headers = {'Authorization': 'Bearer ' + r.json()['access_token']}
library = client.post('/v1/operator/scenario-library', headers=headers).json()['organization_id']


@contextmanager
def scope(tenant, actor='operator'):
    with with_principal(PrincipalContext(tenant_id=tenant, user_id='modes-probe', actor_type=actor)):
        yield


def org(prefix):
    return create_org(client, headers, slug=prefix + '-' + uuid4().hex[:8])


def imported(bundle=None, organization_id=None):
    body = {'slug': 'mode-' + uuid4().hex[:10], 'availability': 'restricted' if organization_id else 'all',
            'organization_id': organization_id, 'bundle': bundle or two_attempt_bundle()}
    response = client.post(BUNDLES + '/import', headers={**headers, 'Idempotency-Key': uuid4().hex}, json=body)
    assert response.status_code == 201, response.text
    return response.json()['scenario_id']


def assign(o, scenario, mode='follow_latest'):
    response = client.post(f"/v1/operator/organizations/{o['organization_id']}/scenarios",
        headers={**headers, 'Idempotency-Key': uuid4().hex}, json={'scenario_id': scenario, 'mode': mode})
    assert response.status_code == 201, response.text
    return response.json()


def edited(number):
    bundle = two_attempt_bundle()
    bundle['manifest']['authored_content']['attempts']['attempt_1']['variants'][0]['prompt'] += f' Revision {number}.'
    return bundle


def push(scenario, expected=1, number=2):
    return client.post(f'{BUNDLES}/{scenario}/push', headers=headers,
        json={'expected_version': expected, 'bundle': edited(number)})


def snapshot(tenant):
    models = (TaskFamilyModel, CaseSpecModel, SourcePackModel, AssessmentRunModel, AssessmentParticipantModel,
              SessionModel, ScenarioAssignmentModel, ScenarioCopyModel, AuditLogModel)
    with scope(tenant), SessionLocal() as db:
        return {model.__tablename__: sorted([dict(row) for row in db.execute(select(model.__table__)).mappings()],
                                            key=lambda row: str(sorted(row.items()))) for model in models}


def participant(o, assignment):
    with scope(o['organization_id']):
        row = create_assessment_participant(tenant_id=o['organization_id'], run_id=UUID(assignment['run_id']),
            participant_label='Synthetic probe', participant_email=uuid4().hex + '@example.invalid')
    return row


def launch(row):
    response = client.post('/v1/assessment-launch', json={'token': row.start_url.split('token=', 1)[1]})
    assert response.status_code == 201, response.text
    return response.json()


def isolation():
    a, b, c, d, e = [org(prefix) for prefix in ('mode-a', 'mode-b', 'mode-c', 'mode-d', 'mode-e')]
    scenario = imported()
    aa, bb, ee = assign(a, scenario), assign(b, scenario, 'pinned'), assign(e, scenario)
    assign(c, imported(organization_id=c['organization_id']))
    assign(d, scenario)
    ta, tb = a['organization_id'], b['organization_id']
    # The shared harness retains fixtures; keep these scenarios out of unrelated organizations' options.
    restricted = client.put(f'/v1/operator/scenarios/{scenario}/registration', headers=headers,
        json={'slug': 'mode-' + uuid4().hex[:10], 'availability': 'restricted', 'organization_id': ta})
    assert restricted.status_code == 200, restricted.text
    assert client.delete(f"/v1/operator/organizations/{d['organization_id']}/scenarios/{scenario}", headers=headers).status_code == 200
    old_participant = participant(a, aa)
    old, pinned = launch(old_participant), launch(participant(b, bb))
    waiting = participant(a, aa)
    before = {o['organization_id']: snapshot(o['organization_id']) for o in (b, c, d)}
    with scope(ta), SessionLocal.begin() as db:
        assert db.scalar(text("SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE relname='scenario_copies'")) is True
        assert db.execute(text('UPDATE assessment_runs SET task_family_id=:family WHERE id=:run'),
            {'family': aa['task_family_id'], 'run': bb['run_id']}).rowcount == 0
        try:
            with db.begin_nested():
                db.execute(text('UPDATE assessment_runs SET task_family_id=:family WHERE id=:run'),
                    {'family': bb['task_family_id'], 'run': aa['run_id']})
        except IntegrityError:
            pass
        else:
            raise AssertionError('cross-tenant family FK was not enforced')
    for actor in ('staff', 'candidate_session'):
        with scope(ta, actor), SessionLocal() as db:
            assert {row.tenant_id for row in db.scalars(select(ScenarioCopyModel))} == {ta}
    for statement, values in (
        ('INSERT INTO scenario_copies (tenant_id,task_family_id,assignment_id,source_version,family_version,created_at,created_by) '
         "VALUES (:tenant,:family,:assignment,1,1,now(),'probe')", {'tenant': tb, 'family': str(uuid4()), 'assignment': bb['id']}),
        ('UPDATE scenario_copies SET tenant_id=:tenant, assignment_id=:assignment WHERE task_family_id=:family',
         {'tenant': tb, 'assignment': bb['id'], 'family': aa['task_family_id']})):
        try:
            with scope(ta), SessionLocal.begin() as db:
                db.execute(text(statement), values)
        except DBAPIError as exc:
            assert 'row-level security' in str(exc.orig)
        else:
            raise AssertionError('foreign copy write was accepted')
    # A library tenant audit after the sync proves that the transaction's GUC was restored.
    changed = push(scenario)
    assert changed.status_code == 200, changed.text
    changes = {row['assignment_id']: row for row in changed.json()['follow_latest']}
    assert set(changes) == {aa['id'], ee['id']}
    for organization, original in ((a, aa), (e, ee)):
        tenant = organization['organization_id']
        assert (changes[original['id']]['from_version'], changes[original['id']]['to_version']) == (1, 2)
        with scope(tenant), SessionLocal() as db:
            assignment = db.get(ScenarioAssignmentModel, original['id'])
            assert assignment.source_version == 2
            assert assignment.task_family_id != original['task_family_id']
            assert db.get(AssessmentRunModel, original['run_id']).task_family_id == assignment.task_family_id
            copies = list(db.scalars(select(ScenarioCopyModel)))
            assert len(copies) == 2
            assert {row.tenant_id for row in copies} == {tenant}
            assert {row.assignment_id for row in copies} == {original['id']}
            assert {(row.task_family_id, row.source_version) for row in copies} == {
                (original['task_family_id'], 1), (assignment.task_family_id, 2)}
    for o in (b, c, d):
        assert snapshot(o['organization_id']) == before[o['organization_id']]
    resumed = client.post('/v1/assessment-launch', json={'token': old_participant.start_url.split('token=', 1)[1]})
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()['session_bootstrap']['task_family_id'] == aa['task_family_id']
    new = launch(waiting)
    with scope(ta), SessionLocal() as db:
        assert db.get(SessionModel, old['session_id']).instrument_snapshot['task_family']['family_version'] == 1
        assert db.get(SessionModel, new['session_id']).instrument_snapshot['task_family']['family_version'] == 2
        assert db.get(AssessmentRunModel, aa['run_id']).task_family_id == db.get(SessionModel, new['session_id']).task_family_id
        assert db.scalar(select(AuditLogModel.id).where(AuditLogModel.action == 'scenario_follow_latest_sync'))
    with scope(library), SessionLocal() as db:
        assert db.scalar(select(AuditLogModel.id).where(AuditLogModel.action == 'scenario_bundle_push'))
    # The participant was issued before the push. Later tasks inherit its session, not its stale family id.
    with scope(ta):
        source = session_repository.get_session(UUID(new['session_id']))
        save_session_in_status(source.model_copy(update={'status': 'scored'}))
        session_repository.append_events(source.id, [{'event_type': 'candidate_preflight_acknowledged', 'payload': {}}], producer='session_lifecycle')
        serve_steps(source.id, tenant_id=ta)
        session_repository.append_events(source.id, [
            {'event_type': 'self_reflection_submitted', 'payload': {}},
            {'event_type': 'feedback_reaction_submitted', 'payload': {}}], producer='session_ingest')
        payload = store.assessment_participants[UUID(new['participant_id'])]
        next_url, _, _ = _ensure_next_assessment_attempt(payload, session_id=source.id, tenant_id=ta)
        next_row = next(row for row in store.assessment_participants.values_where(run_id=aa['run_id']) if row.get('source_session_id') == str(source.id))
        assert next_row['task_family_id'] == str(source.task_family_id)
    assert push(scenario, expected=2, number=3).status_code == 200
    next_launch = client.post('/v1/assessment-launch', json={'token': next_url.split('token=', 1)[1]})
    assert next_launch.status_code == 201, next_launch.text
    with scope(ta), SessionLocal() as db:
        assert db.get(SessionModel, next_launch.json()['session_id']).task_family_id == str(source.task_family_id)
    # T6: corrupt the reference while preserving A's participant and family; no source in A means no session.
    another = participant(a, aa)
    with scope(ta):
        corrupt = store.assessment_participants[another.id]
        corrupt.update(attempt_index=2, attempt_role='final_memo', source_session_id=pinned['session_id'])
        store.assessment_participants[another.id] = corrupt
    count_before = len(snapshot(ta)['sessions'])
    refused = client.post('/v1/assessment-launch', json={'token': another.start_url.split('token=', 1)[1]})
    assert refused.status_code == 409, refused.text
    assert len(snapshot(ta)['sessions']) == count_before
    # T5: both tenants hold revision 1; per-family join and RLS must keep B's family out of A's provenance.
    with scope(ta):
        with build_raw_research_export(run_id=UUID(aa['run_id']), tenant_id=ta) as body:
            with ZipFile(body) as archive:
                rows = [json.loads(line) for line in archive.read('records/sessions.jsonl').splitlines()]
                assert {row['library_scenario_id'] for row in rows} == {scenario}
                assert {row['library_version'] for row in rows} == {1, 2}
                assert bb['task_family_id'] not in {row['task_family_id'] for row in rows}
                assert json.loads(archive.read('manifest.json'))['export_schema_version'] == '1.12'
        with ZipFile(io.BytesIO(build_derived_research_export(run_id=UUID(aa['run_id']), tenant_id=ta))) as archive:
            rows = [json.loads(line) for line in archive.read('records/participant_context.jsonl').splitlines()]
            assert {row['library_version'] for row in rows} == {1, 2}
    # T4: foreign run/family, isolated and foreign dedicated tiers, and non-operator tokens.
    path = f'/v1/operator/organizations/{ta}/scenarios/{scenario}/adopt'
    for family, run in ((bb['task_family_id'], aa['run_id']), (aa['task_family_id'], bb['run_id'])):
        response = client.post(path, headers=headers, json={'task_family_id': family, 'run_id': run})
        assert response.status_code in (404, 422), response.text
    token = provisioned_access_token(role='admin', user_id='adopt-staff', tenant_id=ta).access_token
    response = client.post(path, headers={'Authorization': 'Bearer ' + token},
        json={'task_family_id': aa['task_family_id'], 'run_id': aa['run_id']})
    assert response.status_code in (401, 403), response.text
    for tier in ('isolated_data', 'dedicated'):
        o = org('adopt-tier')
        with scope(o['organization_id']), SessionLocal.begin() as db:
            db.get(TenantConfigModel, o['organization_id']).isolation_tier = tier
        response = client.post(f"/v1/operator/organizations/{o['organization_id']}/scenarios/{scenario}/adopt", headers=headers,
            json={'task_family_id': aa['task_family_id'], 'run_id': aa['run_id']})
        with scope(o['organization_id']), SessionLocal.begin() as db:
            db.get(TenantConfigModel, o['organization_id']).isolation_tier = 'shared'
        assert (response.status_code, response.json()['error_code']) == (409, 'isolated_tenant_unsupported'), response.text
    print('T1-T6: forced RLS, selective sync, frozen attempts, export isolation and adopt negatives passed')


if __name__ == '__main__':
    isolation()
