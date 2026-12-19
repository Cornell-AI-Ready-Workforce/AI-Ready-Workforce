"""Scenario bundles built from the public generator-smoke example, and the library they import into."""
import copy
from pathlib import Path

import pytest
import yaml
from family_unit import bind_flow_config
from scripts.seed_units import folder_unit

SMOKE = Path(__file__).resolve().parents[3] / 'examples/assessments/mint-manifests/generator-smoke'
BUNDLES = '/v1/operator/scenario-library/scenarios'


def smoke_bundle(*, published: bool = True) -> dict:
    from test_authored_manifest_generation import _load_script

    manifest = yaml.safe_load((SMOKE / 'manifest.yaml').read_text(encoding='utf-8'))
    materials = _load_script('curation_sync').load_material_groups(SMOKE / 'materials', include_file=True)
    publish = yaml.safe_load((SMOKE / 'publish.yaml').read_text(encoding='utf-8')) if published else None
    # The folder's own unit, which its manifest binds.
    return {'manifest': manifest, 'publish': publish, 'materials': materials, 'scoring': folder_unit(SMOKE)}


def split_smoke_attempts(manifest: dict) -> None:
    """Give each task one variant and preserve the company for both Assistant sessions."""
    variants = manifest['authored_content']['attempts']['attempt_1']['variants']
    manifest['authored_content']['attempts'] = {'attempt_1': {'variants': [variants[0]]},
                                                'attempt_2': {'variants': [variants[1]]}}
    manifest['variant_intent']['variant_count'] = 1
    manifest['flow_config']['attempt_mode'] = 'two_attempt'
    manifest['flow_config']['attempts'].append({**manifest['flow_config']['attempts'][0],
                                                'key': 'attempt_2', 'pack_variant': 'near_transfer'})


def two_attempt_bundle() -> dict:
    """The smoke bundle with a near-transfer second attempt, as in the authored-manifest tests."""
    bundle = smoke_bundle()
    manifest = bundle['manifest']
    split_smoke_attempts(manifest)
    second = copy.deepcopy(bundle['materials']['attempt_1'])
    for item in second:
        item['content'] = item['content'].replace('CS-10', 'CS-20')
    bundle['materials']['attempt_2'] = second
    # Task 2 needs a unit with a second facts sheet.
    manifest['flow_config'], bundle['scoring'] = bind_flow_config(
        manifest['flow_config'], [bundle['materials']['attempt_1'], second])
    return bundle


def material(bundle: dict, material_id: str, attempt: str = 'attempt_1') -> dict:
    return next(item for item in bundle['materials'][attempt] if item['id'] == material_id)


@pytest.fixture
def bundle_library(client):
    from app.db.session import SessionLocal
    from app.models.organizations import OrganizationModel

    with SessionLocal.begin() as db:
        db.get(OrganizationModel, 'tenant_a').is_scenario_library = True
    return 'tenant_a'


def import_bundle(client, operator_headers, bundle=None, *, slug='bundle-smoke', key='import-1', **registration):
    body = {'slug': slug, 'availability': 'all', **registration,
            'bundle': smoke_bundle() if bundle is None else bundle}
    return client.post(f'{BUNDLES}/import', headers={**operator_headers, 'Idempotency-Key': key}, json=body)


def imported(client, operator_headers, bundle=None, **kwargs) -> str:
    response = import_bundle(client, operator_headers, bundle, **kwargs)
    assert response.status_code == 201, response.text
    return response.json()['scenario_id']


def push(client, operator_headers, scenario_id, bundle, *, expected_version=1, dry_run=False):
    return client.post(f'{BUNDLES}/{scenario_id}/push', headers=operator_headers,
                       json={'expected_version': expected_version, 'bundle': bundle, 'dry_run': dry_run})


def revisions(scenario_id) -> list:
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.assessments import ScenarioRevisionModel

    with SessionLocal() as db:
        return list(db.scalars(select(ScenarioRevisionModel).where(
            ScenarioRevisionModel.task_family_id == scenario_id).order_by(ScenarioRevisionModel.version)))


def family_row(scenario_id):
    from app.db.session import SessionLocal
    from app.models.instruments import TaskFamilyModel

    with SessionLocal() as db:
        return db.get(TaskFamilyModel, scenario_id)


def operator_outcomes(action: str) -> list[str]:
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.events import PlatformOperatorAuditLogModel

    with SessionLocal() as db:
        return list(db.scalars(select(PlatformOperatorAuditLogModel.outcome).where(
            PlatformOperatorAuditLogModel.action == action).order_by(PlatformOperatorAuditLogModel.created_at)))


def acknowledge_preflight(client, sid, headers):
    result = client.post(f"/v1/sessions/{sid}/events", headers=headers, json={"events": [
        {"event_type": "candidate_preflight_acknowledged", "payload": {}},
        {"event_type": "preflight_completed", "payload": {"source": "cowork_preflight"}},
    ]})
    assert result.status_code == 202, result.text
