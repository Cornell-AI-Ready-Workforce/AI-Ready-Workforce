"""A family's scoring unit lives in task_families.scoring_config, survives every writer, freezes in the
session snapshot with its unit_sha256, and never reaches an API or candidate response (L537)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from uuid import UUID

import pytest
import yaml
from aiw_scoring.unit import unit_sha256
from scripts import aiw_ops  # noqa: F401 (puts aiw_ops_lib on the path)
from aiw_ops_lib.scenario_bundles import read_folder

from app.repositories.runtime import case_repository, session_repository
from app.schemas.instrument_integrity import InstrumentSnapshotError, snapshot_scoring_unit
from app.schemas.scoring_units import ScoringUnit
from app.schemas.task_families import TaskFamily, task_family_row
from helpers import create_frozen_session, valid_publish_payload
from scenario_bundle_fixtures import SMOKE, bundle_library, family_row, import_bundle, imported, push, revisions
from scripts.build_recovery_day_unit import recovery_day_unit
from test_authored_manifest_generation import _load_script, _TestPipelineClient
from test_scenario_bundle_push import _changed
from test_ws23_organizations import create_org

__all__ = ['bundle_library']

UNIT = ScoringUnit.model_validate(recovery_day_unit())
UNIT_JSON = UNIT.model_dump(mode='json')
SHA = unit_sha256(UNIT_JSON)
# Publication and activation check that the unit fits the family (L535): the generator-smoke seed and its own unit.
SMOKE_UNIT = ScoringUnit.model_validate(read_folder(SMOKE)['scoring'])
SMOKE_UNIT_JSON = SMOKE_UNIT.model_dump(mode='json')
SMOKE_SHA = unit_sha256(SMOKE_UNIT_JSON)


def _with_unit(family_id, unit: ScoringUnit | None = UNIT) -> None:
    family = case_repository.get_task_family(UUID(str(family_id)))
    assert family is not None
    case_repository.save_task_family(family.model_copy(update={'scoring_unit': unit}))


def _stored_unit(family_id):
    return family_row(str(family_id)).scoring_config


def _published_smoke_family(client, admin_headers, tmp_path):
    """The generator-smoke seed with its own unit, reviewed and published; returns its id and its activation."""
    package = Path(shutil.copytree(SMOKE, tmp_path / 'generator-smoke'))
    manifest = yaml.safe_load((package / 'manifest.yaml').read_text(encoding='utf-8'))
    seed_flow = manifest['flow_config']
    # The pipeline client stores the seed's own unit before the import validates the family.
    family_id = _load_script('import_authored_assessment').import_authored_assessment(
        manifest_path=package / 'manifest.yaml', client=_TestPipelineClient(client, admin_headers, unit=SMOKE_UNIT_JSON),
        poll_deadline_seconds=30.0, poll_interval=0.01, idempotency_suffix=None,
        review_note='Named test curator reviewed the seed.')['task_family_id']
    review = client.post(f'/v1/task-families/{family_id}/review', headers=admin_headers,
                         json={'decision': 'approve', 'review_note': 'ready'})
    assert review.status_code == 200, review.text
    # The review endpoint validates a dumped family; the unit must survive that round trip.
    assert _stored_unit(family_id) == SMOKE_UNIT_JSON
    published = client.post(f'/v1/task-families/{family_id}/publish', headers=admin_headers,
                            json=valid_publish_payload())
    assert published.status_code == 200, published.text

    def activate():
        return client.post(f'/v1/task-families/{family_id}/activate', headers=admin_headers, json={
            'variant_count': manifest['variant_intent']['variant_count'],
            'authored_content': manifest['authored_content'], 'flow_config': seed_flow,
            'source_packs': _load_script('curation_sync').load_material_groups(package / 'materials'),
            'review_note': 'Named operator approved the complete family.'})

    return family_id, activate


def test_the_family_row_stores_the_unit_and_a_read_returns_it():
    family = create_frozen_session(unit=False).task_family_id
    assert _stored_unit(family) == {}
    assert case_repository.get_task_family(family).scoring_unit is None

    _with_unit(family)

    assert _stored_unit(family) == UNIT_JSON
    stored = case_repository.get_task_family(family)
    assert stored.scoring_unit == UNIT
    assert 'scoring_unit' not in stored.model_dump(mode='json')
    assert task_family_row(stored)['scoring_config'] == UNIT_JSON
    assert TaskFamily.model_validate(task_family_row(stored)).scoring_unit == UNIT
    _with_unit(family, None)
    assert _stored_unit(family) == {}


def test_review_and_publish_keep_the_unit_and_responses_leave_it_out(client, admin_headers, tmp_path):
    family_id, _ = _published_smoke_family(client, admin_headers, tmp_path)

    assert _stored_unit(family_id) == SMOKE_UNIT_JSON
    for path in (f'/v1/task-families/{family_id}', '/v1/task-families'):
        response = client.get(path, headers=admin_headers)
        assert response.status_code == 200, response.text
        assert family_id in response.text
        for leaked in ('scoring_unit', 'scoring_config', SMOKE_SHA, SMOKE_UNIT.binding):
            assert leaked not in response.text


def test_activation_keeps_the_unit(client, admin_headers, tmp_path):
    family_id, activate = _published_smoke_family(client, admin_headers, tmp_path)

    response = activate()

    assert response.status_code == 200, response.text
    assert case_repository.get_task_family(UUID(family_id)).version == 2
    assert _stored_unit(family_id) == SMOKE_UNIT_JSON
    assert 'scoring_unit' not in response.text and SMOKE_SHA not in response.text


def test_the_assigned_copy_carries_the_library_unit(client, operator_headers, bundle_library):
    scenario_id = imported(client, operator_headers, read_folder(SMOKE))
    assert _stored_unit(scenario_id) == SMOKE_UNIT_JSON
    org = create_org(client, operator_headers, slug='unit-copy', domain='unit-copy.example')['organization_id']

    assigned = client.post(f'/v1/operator/organizations/{org}/scenarios',
                           headers={**operator_headers, 'Idempotency-Key': 'unit-copy'}, json={'scenario_id': scenario_id})

    assert assigned.status_code == 201, assigned.text
    copy_id = assigned.json()['task_family_id']
    assert copy_id != scenario_id
    assert _stored_unit(copy_id) == SMOKE_UNIT_JSON
    assert 'scoring_unit' not in assigned.text


@pytest.mark.parametrize('action', ['import', 'push'])
def test_a_reused_version_label_refuses_the_import_and_the_push(client, operator_headers, bundle_library,
                                                                 monkeypatch, action):
    from app.services import scenario_bundles

    scenario_id = imported(client, operator_headers, key='label-base') if action == 'push' else None
    real_build, calls = scenario_bundles.build_scenario_content, []

    def build_with_unit(*args, **kwargs):
        built = real_build(*args, **kwargs)
        built.family = built.family.model_copy(update={'scoring_unit': UNIT})
        return built

    def refuse(db, tenant_id, unit):
        calls.append((tenant_id, unit))
        raise scenario_bundles.ScoringUnitError(f'scoring_version_label_reused:{unit.version_label}')

    monkeypatch.setattr(scenario_bundles, 'build_scenario_content', build_with_unit)
    monkeypatch.setattr(scenario_bundles, 'check_version_label_unused', refuse)
    response = (push(client, operator_headers, scenario_id, _changed()) if action == 'push'
                else import_bundle(client, operator_headers, slug='label-new', key='label-new'))

    assert response.status_code == 422, response.text
    assert response.json()['error_code'] == 'scoring_version_label_reused'
    assert calls == [(bundle_library, UNIT)]
    if action == 'push':
        assert (family_row(scenario_id).version, len(revisions(scenario_id))) == (1, 1)
        assert _stored_unit(scenario_id) == SMOKE_UNIT_JSON
    else:
        # The refused import registered nothing, so the same slug and key import once the check passes.
        monkeypatch.undo()
        assert import_bundle(client, operator_headers, slug='label-new', key='label-new').status_code == 201


def test_the_snapshot_freezes_the_unit_with_its_sha():
    family = case_repository.get_task_family(create_frozen_session(unit=False).task_family_id)
    from app.services.instrument_snapshot import INSTRUMENT_SNAPSHOT_VERSION, build_instrument_snapshot

    without = build_instrument_snapshot(family, tenant_id='tenant_a')
    frozen = build_instrument_snapshot(family.model_copy(update={'scoring_unit': UNIT}), tenant_id='tenant_a')

    assert 'scoring_unit' not in without and snapshot_scoring_unit(without) is None
    assert frozen['scoring_unit'] == {**UNIT_JSON, 'unit_sha256': SHA}
    # The plan cut the version bump (section 12).
    assert frozen['snapshot_version'] == without['snapshot_version'] == INSTRUMENT_SNAPSHOT_VERSION == '1.1'
    assert snapshot_scoring_unit(frozen) == (UNIT, SHA)
    assert json.loads(json.dumps(frozen))['scoring_unit'] == frozen['scoring_unit']


FROZEN = {**UNIT_JSON, 'unit_sha256': SHA}


@pytest.mark.parametrize(('frozen', 'code'), [
    (None, 'malformed'),
    ({key: value for key, value in FROZEN.items() if key != 'unit_sha256'}, 'malformed'),
    ({key: value for key, value in FROZEN.items() if key != 'files'}, 'malformed'),
    ({**FROZEN, 'extra': 'x'}, 'malformed'),
    ({**FROZEN, 'unit_sha256': '0' * 64}, 'integrity_mismatch'),
    ({**FROZEN, 'files': {**UNIT.files, UNIT.binding: UNIT.files[UNIT.binding] + ' '}}, 'integrity_mismatch'),
    ({**FROZEN, 'version_label': 'recovery_day_v2'}, 'integrity_mismatch'),
])
def test_a_changed_frozen_unit_is_refused(frozen, code):
    snapshot = {**create_frozen_session().instrument_snapshot, 'scoring_unit': frozen}

    with pytest.raises(InstrumentSnapshotError, match=f'^session_instrument_snapshot_{code}:scoring_unit$'):
        snapshot_scoring_unit(snapshot)


def _candidate_paths(client) -> list[str]:
    """Every GET route a candidate can call with only its session id (OpenAPI lists the mounted routes)."""
    paths = client.get('/openapi.json').json()['paths']
    return ['/v1/sessions'] + sorted(
        path for path, operations in paths.items() if 'get' in operations
        and path.startswith(('/v1/sessions/{session_id}', '/v1/assessment-sessions/{session_id}'))
        and path.count('{') == 1)


def test_no_candidate_response_carries_the_scoring_unit(client, admin_headers, tmp_path):
    family_id, _ = _published_smoke_family(client, admin_headers, tmp_path)
    run = client.post('/v1/assessment-runs', headers=admin_headers, json={
        'title': 'Unit leak check', 'task_family_id': family_id,
        'policy': {'condition_assignment': 'fixed', 'feedback_condition': 'ai_feedback'}})
    assert run.status_code == 201, run.text
    participant = client.post(f"/v1/assessment-runs/{run.json()['id']}/participants", headers=admin_headers,
                              json={'participant_label': 'Unit leak', 'participant_email': 'unit-leak@example.test'})
    assert participant.status_code == 201, participant.text
    token = participant.json()['start_url'].split('token=', 1)[1]

    launches = [client.post('/v1/assessment-launch', json={'token': token}) for _ in range(2)]

    assert [response.status_code for response in launches] == [201, 200], launches[0].text
    session_id = launches[0].json()['session_id']
    # The session froze the unit, so a leak would show in what follows.
    assert snapshot_scoring_unit(session_repository.get_session(UUID(session_id)).instrument_snapshot) == (
        SMOKE_UNIT, SMOKE_SHA)
    headers = {'Authorization': f"Bearer {launches[0].json()['access_token']}"}
    # The workspace reads open after the preflight acknowledgement.
    acknowledged = client.post(f'/v1/sessions/{session_id}/events', headers=headers, json={'events': [{
        'event_type': 'candidate_preflight_acknowledged', 'payload': {'acknowledged_items': [
            'task_expectations', 'ai_policy', 'scoring_criteria', 'timebox', 'data_use', 'feedback_visibility'],
            'mode': 'assessment', 'candidate_feedback_visibility': 'summary'}}]})
    assert acknowledged.status_code == 202, acknowledged.text
    responses = {path: client.get(path.replace('{session_id}', session_id), headers=headers)
                 for path in _candidate_paths(client)}
    opened = {path for path, response in responses.items() if response.status_code == 200}
    assert {'/v1/sessions/{session_id}', '/v1/sessions/{session_id}/workspace/context',
            '/v1/sessions/{session_id}/workspace/runtime-profile'} <= opened, sorted(opened)
    checked = [('/v1/assessment-launch', launch) for launch in launches] + [
        ('/v1/sessions/{session_id}/events', acknowledged), *responses.items()]
    for path, response in checked:
        for leaked in ('scoring_unit', 'unit_sha256', SMOKE_SHA, SMOKE_UNIT.rubric, SMOKE_UNIT.binding):
            assert leaked not in response.text, (path, response.status_code)
