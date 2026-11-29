"""Adoption compares instruments without rewriting authoring history."""
from copy import deepcopy
from uuid import UUID
import pytest
from sqlalchemy import select
from app.db.session import SessionLocal
from app.models.assessments import AssessmentRunModel, ScenarioAssignmentModel
from app.models.instruments import TaskFamilyModel, SourcePackModel, CaseSpecModel
from app.models.sessions import SessionModel
from retired_rows import MOVES, detail
from scenario_bundle_fixtures import bundle_library, imported
from test_scenario_assignment_modes import assign
from test_scenario_version_reassignment import stored
from test_ws23_organizations import create_org

__all__ = ['bundle_library']


@pytest.mark.parametrize('path', [
    ('flow_config', 'scoring_binding', 'id'), ('case', 'simulator_template_id'),
    ('pack', 'template_id'), ('pack', 'preset_id'), ('pack', 'materials', 0, 'id'),
    ('case', 'simulator_block_ids'), ('case', 'simulator_tool_ids'),
])
def test_adopt_compares_content_identifiers(path):
    from app.services.scenario_adopt import _normalized, _different_paths
    snapshot = {'task_family': {}, 'case': {'blueprint_validation': {}, 'simulator_template_id': 'template',
        'simulator_block_ids': ['block'], 'simulator_tool_ids': ['tool']},
        'pack': {'template_id': 'template', 'preset_id': 'preset', 'materials': [{'id': 'source'}]},
        'flow_config': {'scoring_binding': {'id': 'study1'}}, 'simulation_spec': {}}
    changed = deepcopy(snapshot)
    parent = changed
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = ['different'] if isinstance(parent[path[-1]], list) else 'different'
    assert _different_paths(_normalized(snapshot, {}), _normalized(changed, {})) == [
        '/' + '/'.join(map(str, path)) + ('/0' if isinstance(parent[path[-1]], list) else '')]


@pytest.mark.parametrize('path,equal', [
    (('case', 'source_pack_id'), False), (('rubric', 'id'), False),
    (('flow_config', 'rubric_id'), False), (('simulation_spec', 'id'), False),
    (('case', 'context_pack_id'), True), (('pack', 'permissions', 'context_pack_id'), True),
])
def test_adopt_identity_to_null_is_equal_only_at_context_pack_paths(path, equal):
    from app.services.scenario_adopt import _normalized, _different_paths
    snapshot = {'task_family': {}, 'case': {'blueprint_validation': {}},
                'pack': {'permissions': {}}, 'rubric': {}, 'flow_config': {}, 'simulation_spec': {}}
    parent = snapshot
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = 'row-id'
    changed = deepcopy(snapshot)
    parent = changed
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = None
    identities = {'row-id': '<pack:0>'}
    differences = _different_paths(_normalized(snapshot, identities), _normalized(changed, identities))
    assert differences == ([] if equal else ['/' + '/'.join(path)])


def test_adopt_preserves_the_role_of_each_identity():
    from app.services.scenario_adopt import _normalized, _different_paths
    snapshot = {'task_family': {}, 'case': {'blueprint_validation': {}, 'source_pack_id': 'first'},
                'pack': {}, 'simulation_spec': {}}
    changed = deepcopy(snapshot)
    changed['case']['source_pack_id'] = 'second'
    identities = {'first': '<pack:0>', 'second': '<pack:1>'}
    assert _different_paths(_normalized(snapshot, identities), _normalized(changed, identities)) == ['/case/source_pack_id']


@pytest.fixture
def adopt_target(client, operator_headers, bundle_library):
    scenario = imported(client, operator_headers)
    org = create_org(client, operator_headers)
    from app.core.principal_context import PrincipalContext, with_principal
    from app.repositories.family_content import load_family_content
    from app.repositories.store import store
    from app.services.scenario_copies import _copy_content
    from app.services.assessment_runs_lifecycle import create_assessment_run
    from app.schemas.contracts import AssessmentRunPolicy
    with SessionLocal() as db:
        content = load_family_content(store, db, UUID(scenario), tenant_id=bundle_library)
    with with_principal(PrincipalContext(tenant_id=org['organization_id'], user_id='adopt', actor_type='operator')), SessionLocal.begin() as db:
        local_id = _copy_content(db, content, org['organization_id'])
        run = create_assessment_run(tenant_id=org['organization_id'], title='Adopt', status_value='active',
            created_by='adopt', task_family_id=local_id, attempt_keys=None,
            policy=AssessmentRunPolicy(condition_assignment='fixed', feedback_condition='ai_feedback'), db=db)
        row = {'task_family_id': str(local_id), 'run_id': str(run.id), 'tenant_id': org['organization_id']}
    path = f"/v1/operator/organizations/{org['organization_id']}/scenarios/{scenario}"
    with SessionLocal.begin() as db:
        family = db.get(TaskFamilyModel, row['task_family_id'])
        family.version = 7
        case = db.get(CaseSpecModel, family.case_id)
        case.updated_at = case.updated_at.replace(year=2025)
        pack = db.get(SourcePackModel, family.flow_config['attempts'][0]['source_pack_id'])
        pack.updated_at = pack.updated_at.replace(year=2025)
    return path + '/adopt', row


def test_adopt_ignores_only_approved_timestamps_and_preserves_instrument(client, operator_headers, adopt_target):
    from app.models.assessments import ScenarioCopyModel
    path, row = adopt_target
    body = {'task_family_id': row['task_family_id'], 'run_id': row['run_id']}
    before = [(model, key, stored(model, key)) for model, key in (
        (TaskFamilyModel, row['task_family_id']), (AssessmentRunModel, row['run_id']))]
    dry = client.post(path, headers=operator_headers, json={**body, 'dry_run': True})
    assert dry.status_code == 200, dry.text
    assert dry.json()['differing_paths'] == []
    with SessionLocal() as db:
        assert db.scalar(select(ScenarioAssignmentModel.id).where(ScenarioAssignmentModel.removed_at.is_(None))) is None
    response = client.post(path, headers=operator_headers, json=body)
    assert response.status_code == 200, response.text
    assignment = response.json()['assignment']
    assert assignment['mode'] == 'pinned' and assignment['source_version'] == 1
    for model, key, original in before:
        assert stored(model, key) == original
    with SessionLocal() as db:
        copy = db.get(ScenarioCopyModel, (row['tenant_id'], row['task_family_id']))
        assert (copy.source_version, copy.family_version) == (1, 7)


def test_adopt_dry_run_never_takes_an_exclusive_row_lock(client, operator_headers, adopt_target):
    from sqlalchemy import event
    from app.db.session import engine
    path, row = adopt_target
    locks = []
    def capture(conn, cursor, statement, parameters, context, executemany):
        if 'FOR UPDATE' in statement or 'FOR SHARE' in statement:
            locks.append(statement)
    event.listen(engine, 'before_cursor_execute', capture)
    try:
        response = client.post(path, headers=operator_headers,
            json={'task_family_id': row['task_family_id'], 'run_id': row['run_id'], 'dry_run': True})
    finally:
        event.remove(engine, 'before_cursor_execute', capture)
    assert response.status_code == 200, response.text
    assert locks and all('FOR UPDATE' not in statement for statement in locks)


@pytest.mark.parametrize('field', ['approved_by', 'review_note', 'content'])
def test_adopt_reports_paths_without_values_and_refuses_other_differences(client, operator_headers, adopt_target, field):
    path, row = adopt_target
    with SessionLocal.begin() as db:
        family = db.get(TaskFamilyModel, row['task_family_id'])
        pack = db.get(SourcePackModel, family.flow_config['attempts'][0]['source_pack_id'])
        if field == 'content':
            materials = deepcopy(pack.materials)
            materials[0]['content'] += ' confidential mismatch'
            pack.materials = materials
        else:
            setattr(pack, field, 'confidential mismatch')
    body = {'task_family_id': row['task_family_id'], 'run_id': row['run_id']}
    dry = client.post(path, headers=operator_headers, json={**body, 'dry_run': True})
    assert dry.status_code == 200, dry.text
    assert dry.json()['differing_paths']
    assert 'confidential mismatch' not in dry.text
    refused = client.post(path, headers=operator_headers, json=body)
    assert (refused.status_code, refused.json()['error_code']) == (409, 'adopt_content_mismatch')
    assert 'confidential mismatch' not in refused.text
    with SessionLocal() as db:
        assert db.scalar(select(ScenarioAssignmentModel.id).where(ScenarioAssignmentModel.removed_at.is_(None))) is None


def test_adopt_records_current_version_and_exports_older_snapshots_with_null_library_version(
        client, operator_headers, adopt_target):
    import io
    import json
    from uuid import uuid4
    from zipfile import ZipFile
    from app.core.principal_context import PrincipalContext, with_principal
    from app.repositories.runtime import session_repository
    from app.repositories.store import store
    from app.services.assessment_runs_lifecycle import create_assessment_participant
    from app.services.research_exports import build_raw_research_export, build_derived_research_export
    path, row = adopt_target
    tenant = row['tenant_id']
    with with_principal(PrincipalContext(tenant_id=tenant, user_id='adopt-export', actor_type='operator')):
        participant = create_assessment_participant(tenant_id=tenant, run_id=UUID(row['run_id']),
            participant_label='Current', participant_email='current@example.invalid')
    launched = client.post('/v1/assessment-launch', json={'token': participant.start_url.split('token=', 1)[1]})
    assert launched.status_code == 201, launched.text
    session_id = UUID(launched.json()['session_id'])
    original = stored(SessionModel, str(session_id))
    with with_principal(PrincipalContext(tenant_id=tenant, user_id='adopt-export', actor_type='operator')):
        current = session_repository.get_session(session_id)
        snapshot = deepcopy(current.instrument_snapshot)
        snapshot['task_family']['family_version'] = 6
        snapshot['task_family']['version'] = 6
        snapshot['simulation_spec']['version'] = '6'
        historical = current.model_copy(update={'id': uuid4(), 'instrument_snapshot': snapshot})
        session_repository.save_session(historical)
        prior = create_assessment_participant(tenant_id=tenant, run_id=UUID(row['run_id']),
            participant_label='Historical', participant_email='historical@example.invalid')
        payload = store.assessment_participants[prior.id]
        payload['session_id'] = str(historical.id)
        store.assessment_participants[prior.id] = payload
    adopted = client.post(path, headers=operator_headers,
        json={'task_family_id': row['task_family_id'], 'run_id': row['run_id']})
    assert adopted.status_code == 200, adopted.text
    assert stored(SessionModel, str(session_id)) == original
    with with_principal(PrincipalContext(tenant_id=tenant, user_id='adopt-export', actor_type='operator')):
        with build_raw_research_export(run_id=UUID(row['run_id']), tenant_id=tenant) as body:
            with ZipFile(body) as archive:
                sessions = {r['id']: r for r in map(json.loads, archive.read('records/sessions.jsonl').splitlines())}
                assert sessions[str(current.id)]['library_version'] == 1
                assert sessions[str(historical.id)]['library_version'] is None
                assert {r['library_scenario_id'] for r in sessions.values()} == {adopted.json()['scenario_id']}
                schema = json.loads(archive.read('schema/records.json'))
                assert schema['sessions']['columns']['library_version'] == 'INTEGER'
        with ZipFile(io.BytesIO(build_derived_research_export(run_id=UUID(row['run_id']), tenant_id=tenant))) as archive:
            assert {r['library_version'] for r in map(json.loads, archive.read('records/participant_context.jsonl').splitlines())} == {None, 1}


def test_adopt_is_allowed_for_the_local_dedicated_tenant(client, operator_headers, adopt_target, monkeypatch):
    from app.core.config import get_settings
    from app.models.organizations import OrganizationModel, TenantConfigModel
    path, row = adopt_target
    with SessionLocal.begin() as db:
        org = db.get(OrganizationModel, row['tenant_id'])
        slug = org.slug
        db.get(TenantConfigModel, row['tenant_id']).isolation_tier = 'dedicated'
    settings = get_settings()
    for name, value in {'deploy_tier': 'dedicated', 'dedicated_tenant_id': row['tenant_id'],
                        'dedicated_tenant_slug': slug}.items():
        monkeypatch.setattr(settings, name, value)
    adopted = client.post(path, headers=operator_headers,
        json={'task_family_id': row['task_family_id'], 'run_id': row['run_id']})
    assert adopted.status_code == 200, adopted.text
    assert adopted.json()['assignment']['mode'] == 'pinned'


def test_adopt_refuses_retired_library_and_dry_run_does_not_predict_an_active_assignment(
        client, operator_headers, adopt_target):
    path, row = adopt_target
    body = {'task_family_id': row['task_family_id'], 'run_id': row['run_id']}
    scenario = path.split('/scenarios/')[1].split('/')[0]
    response = client.post('/v1/operator/scenario-library/task-families/' + scenario + '/retire', headers=operator_headers)
    assert response.status_code == 200, response.text
    for dry_run in (True, False):
        response = client.post(path, headers=operator_headers, json={**body, 'dry_run': dry_run})
        assert (response.status_code, response.json().get('error_code')) == (409, 'scenario_retired')


@pytest.mark.parametrize('dry_run', [True, False])
def test_adopt_refuses_a_family_on_a_retired_protocol_before_any_write(client, operator_headers, adopt_target, dry_run):
    path, row = adopt_target
    with SessionLocal.begin() as db:
        family = db.get(TaskFamilyModel, row['task_family_id'])
        family.flow_config = {**family.flow_config, 'scoring_protocol': MOVES, 'scoring_binding': None}
    response = client.post(path, headers=operator_headers,
        json={'task_family_id': row['task_family_id'], 'run_id': row['run_id'], 'dry_run': dry_run})
    assert response.status_code == 409, response.text
    assert (response.json()['error_code'], response.json()['detail']) == (
        'scoring_protocol_retired', detail(MOVES))
    with SessionLocal() as db:
        assert db.scalars(select(ScenarioAssignmentModel).where(
            ScenarioAssignmentModel.tenant_id == row['tenant_id'])).all() == []


def test_adopt_refuses_to_relabel_an_existing_copy_as_another_scenario(client, operator_headers, bundle_library):
    first = imported(client, operator_headers)
    org = create_org(client, operator_headers)
    original = assign(client, operator_headers, org, first, mode='pinned').json()
    base = f"/v1/operator/organizations/{org['organization_id']}/scenarios/"
    assert client.delete(base + first, headers=operator_headers).status_code == 200
    second = imported(client, operator_headers, slug='equal-second', key='second-import')
    body = {'task_family_id': original['task_family_id'], 'run_id': original['run_id']}
    for dry_run in (True, False):
        response = client.post(base + second + '/adopt', headers=operator_headers, json={**body, 'dry_run': dry_run})
        assert (response.status_code, response.json().get('error_code')) == (409, 'scenario_copy_already_recorded')
