"""Audit probes for the internal scenario library: end-to-end operator flow and known limits."""
from pathlib import Path

import pytest
from sqlalchemy import select

from test_ws23_organizations import create_org
from test_ws23_scenarios import scenario_library as scenario_library

ROOT = Path(__file__).resolve().parents[3]
MANIFEST = ROOT / 'examples/assessments/mint-manifests/generator-smoke/manifest.yaml'


def assign(client, operator_headers, org, scenario_id, key):
    return client.post(f"/v1/operator/organizations/{org['organization_id']}/scenarios",
                       headers={**operator_headers, 'Idempotency-Key': key}, json={'scenario_id': scenario_id})


def test_operator_lists_assigns_sees_run_and_removes(client, operator_headers, scenario_library):
    listing = client.get('/v1/operator/scenarios', headers=operator_headers)
    assert listing.status_code == 200, listing.text
    assert [item['slug'] for item in listing.json()['items']] == ['generator-smoke']
    detail = client.get(f'/v1/operator/scenarios/{scenario_library}', headers=operator_headers).json()
    assert detail['registered'] is True and detail['status'] == 'published'
    org = create_org(client, operator_headers, slug='scn-audit', domain='scn-audit.example')
    options = client.get(f"/v1/operator/organizations/{org['organization_id']}/scenario-options", headers=operator_headers)
    assert [item['id'] for item in options.json()['items']] == [scenario_library]
    assigned = assign(client, operator_headers, org, scenario_library, 'flow-1')
    assert assigned.status_code == 201, assigned.text
    rows = client.get(f"/v1/operator/organizations/{org['organization_id']}/scenarios", headers=operator_headers).json()['items']
    assert [row['scenario_id'] for row in rows] == [scenario_library]
    runs = client.get(f"/v1/operator/organizations/{org['organization_id']}/assessment-runs", headers=operator_headers)
    assert runs.status_code == 200, runs.text
    assert [run['id'] for run in runs.json()['items']] == [assigned.json()['run_id']]
    removed = client.delete(f"/v1/operator/organizations/{org['organization_id']}/scenarios/{scenario_library}", headers=operator_headers)
    assert removed.status_code == 200 and removed.json()['removed_at'] is not None
    assert client.get(f"/v1/operator/organizations/{org['organization_id']}/scenarios", headers=operator_headers).json()['items'] == []
    # Removal keeps the run: the operator run list still reports it.
    after = client.get(f"/v1/operator/organizations/{org['organization_id']}/assessment-runs", headers=operator_headers).json()['items']
    print('AUDIT runs after removal:', [(run['id'], run['status']) for run in after])


def test_gap2_wrapper_lifecycle_is_retire_only_and_sync_scripts_ignore_operator_token(client, operator_headers, scenario_library, monkeypatch):
    from app.main import app
    from scripts import curation_sync, sync_family
    from scripts.generation_tooling import client_from_args

    wrapper = sorted((path.removeprefix('/v1/operator/scenario-library'), sorted(ops))
                     for path, ops in app.openapi()['paths'].items() if path.startswith('/v1/operator/scenario-library/'))
    print('AUDIT wrapper routes:', wrapper)
    # Twelve authoring routes plus the five scenario-bundle routes (import, pull, revisions, push, revert).
    assert wrapper == [
        ('/business-context/packs', ['post']), ('/business-context/packs/{pack_id}/draft-task-family', ['post']),
        ('/jobs/{job_id}', ['get']), ('/jobs/{job_id}/result', ['get']), ('/scenarios/import', ['post']),
        ('/scenarios/{scenario_id}/bundle', ['get']), ('/scenarios/{scenario_id}/push', ['post']),
        ('/scenarios/{scenario_id}/revert', ['post']), ('/scenarios/{scenario_id}/revisions', ['get']),
        ('/source-packs/{pack_id}', ['patch']), ('/source-packs/{pack_id}/approve', ['post']),
        ('/task-families/{family_id}', ['get']), ('/task-families/{family_id}/data-pack/validate', ['post']),
        ('/task-families/{family_id}/preview-session', ['post']), ('/task-families/{family_id}/publish', ['post']),
        ('/task-families/{family_id}/retire', ['post']), ('/task-families/{family_id}/review', ['post']),
    ]
    assert not any(token in path for path, _ in wrapper for token in ('activate', 'lifecycle', 'unpublish', 'archive'))
    for suffix in ('activate', 'lifecycle'):
        response = client.post(f'/v1/operator/scenario-library/task-families/{scenario_library}/{suffix}',
                               headers=operator_headers, json={})
        assert response.status_code in (404, 405), response.text
    monkeypatch.setenv('AIW_OPERATOR_TOKEN', 'operator-token')
    monkeypatch.delenv('AIW_BOOTSTRAP_TOKEN', raising=False)
    monkeypatch.delenv('AIW_API_TOKEN', raising=False)
    for module, extra in ((sync_family, ['--manifest', str(MANIFEST)]), (curation_sync, ['--dir', str(MANIFEST.parent / 'materials')])):
        args = module._parser().parse_args(['--family', scenario_library, *extra])
        assert not hasattr(args, 'operator_token')
        with pytest.raises(RuntimeError, match='authentication required'):
            client_from_args(args)


def test_gap2_archived_library_family_lists_as_retired_and_is_not_assignable(client, operator_headers, scenario_library):
    from app.db.session import SessionLocal
    from app.models.instruments import TaskFamilyModel

    with SessionLocal.begin() as db:
        db.get(TaskFamilyModel, scenario_library).template_lifecycle_status = 'archived'
    item = client.get(f'/v1/operator/scenarios/{scenario_library}', headers=operator_headers).json()
    org = create_org(client, operator_headers)
    response = assign(client, operator_headers, org, scenario_library, 'archived')
    print('AUDIT archived family: status', item['status'], 'assign', response.status_code)
    assert item['status'] == 'retired'
    assert response.status_code == 409 and response.json()['error_code'] == 'scenario_retired'


def test_gap3_activate_increments_version_and_creates_a_new_assignment(client, operator_headers, admin_headers, scenario_library):
    from app.db.session import SessionLocal
    from app.models.instruments import TaskFamilyModel
    from scripts.sync_family import sync_family
    from scenario_bundle_fixtures import SMOKE
    from test_authored_manifest_generation import _TestPipelineClient

    org = create_org(client, operator_headers)
    first = assign(client, operator_headers, org, scenario_library, 'v1').json()
    assert client.delete(f"/v1/operator/organizations/{org['organization_id']}/scenarios/{scenario_library}", headers=operator_headers).status_code == 200
    with SessionLocal() as db:
        before = db.get(TaskFamilyModel, scenario_library).version
    # The library is tenant_a here; production has no operator path to this call (gap 2).
    # The scenario_library fixture imports the smoke folder, whose manifest binds the folder's own scoring unit.
    synced = sync_family(family_id=scenario_library, manifest_path=SMOKE / 'manifest.yaml', client=_TestPipelineClient(client, admin_headers))
    assert synced['family']['id'] == scenario_library
    with SessionLocal() as db:
        rows = db.scalars(select(TaskFamilyModel).where(TaskFamilyModel.id == scenario_library)).all()
    assert len(rows) == 1 and rows[0].version == before + 1
    again = assign(client, operator_headers, org, scenario_library, 'v2')
    assert again.status_code == 201, again.text
    assert again.json()['source_version'] == before + 1
    assert again.json()['task_family_id'] != first['task_family_id']
    assert again.json()['run_id'] != first['run_id']
    fresh = create_org(client, operator_headers, slug='fresh', domain='fresh.example')
    new_org = assign(client, operator_headers, fresh, scenario_library, 'v2-fresh')
    assert new_org.status_code == 201 and new_org.json()['source_version'] == before + 1
    assert first['source_version'] == before


def test_gap4_assignment_arm_is_operator_selectable_and_bonus_is_not(client, operator_headers, scenario_library):
    from app.db.session import SessionLocal
    from app.main import app
    from app.models.assessments import AssessmentRunModel

    org = create_org(client, operator_headers)
    path = f"/v1/operator/organizations/{org['organization_id']}/scenarios"
    bonus = {'scenario_id': scenario_library, 'feedback_condition': 'ai_feedback_chat', 'improvement_bonus': True}
    rejected = client.post(path, headers={**operator_headers, 'Idempotency-Key': 'arm'}, json=bonus)
    assert rejected.status_code == 422
    arm = {'scenario_id': scenario_library, 'condition_assignment': 'fixed', 'feedback_condition': 'ai_feedback_chat'}
    created = client.post(path, headers={**operator_headers, 'Idempotency-Key': 'arm-ok'}, json=arm).json()
    with SessionLocal() as db:
        runs = db.scalars(select(AssessmentRunModel).where(AssessmentRunModel.organization_id == org['organization_id'])).all()
    assert [run.id for run in runs] == [created['run_id']]
    policy = runs[0].policy
    assert (policy['condition_assignment'], policy['feedback_condition'], policy['improvement_bonus']) == ('fixed', 'ai_feedback_chat', False)
    run_paths = {path: sorted(ops) for path, ops in app.openapi()['paths'].items()
                 if path.startswith('/v1/operator/') and 'assessment-runs' in path}
    print('AUDIT operator run routes:', run_paths)
    # Starting a research export job reads the run; no operator route changes it.
    export_start = '/v1/operator/organizations/{organization_id}/assessment-runs/{run_id}/research-export/{kind}'
    assert run_paths.pop(export_start) == ['post']
    assert run_paths and all(ops == ['get'] for ops in run_paths.values())


def test_gap5_unregistered_family_is_listed_but_not_assignable(client, operator_headers, scenario_library):
    from app.db.session import SessionLocal
    from app.models.assessments import ScenarioRegistrationModel

    with SessionLocal.begin() as db:
        db.delete(db.get(ScenarioRegistrationModel, scenario_library))
    item = client.get(f'/v1/operator/scenarios/{scenario_library}', headers=operator_headers).json()
    assert item['registered'] is False and item['slug'] is None
    org = create_org(client, operator_headers)
    assert client.get(f"/v1/operator/organizations/{org['organization_id']}/scenario-options", headers=operator_headers).json()['items'] == []
    response = assign(client, operator_headers, org, scenario_library, 'unregistered')
    assert response.status_code == 409 and response.json()['error_code'] == 'scenario_unavailable'


def test_gap8_assigned_copy_has_new_case_id_and_calibration_is_staff_only(client, operator_headers, scenario_library):
    from app.db.session import SessionLocal
    from app.models.entities import CalibrationCohortModel
    from app.models.instruments import TaskFamilyModel

    org = create_org(client, operator_headers)
    assigned = assign(client, operator_headers, org, scenario_library, 'calibration').json()
    with SessionLocal() as db:
        library_case = db.get(TaskFamilyModel, scenario_library).case_id
        copy_case = db.get(TaskFamilyModel, assigned['task_family_id']).case_id
    assert library_case != copy_case
    assert not {'scenario_id', 'task_family_id', 'source_version'} & set(CalibrationCohortModel.__table__.columns.keys())
    for path in ('/v1/calibration/cohorts/any', '/v1/calibration/assessment-sample-status'):
        assert client.get(path, headers=operator_headers).status_code in (401, 403)
