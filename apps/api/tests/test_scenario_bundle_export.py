import copy
import json

import pytest

from scenario_bundle_fixtures import (BUNDLES, bundle_library, family_row, imported, material, operator_outcomes, push,
    revisions, smoke_bundle)
from retired_rows import RETIRED, label

__all__ = ['bundle_library']


def _edited():
    bundle = smoke_bundle()
    queue = material(bundle, 'escalation_queue')
    queue['content'] = queue['content'].replace('CS-10', 'CS-12')
    return bundle


def test_export_returns_each_revision_exactly_as_submitted(client, operator_headers, bundle_library):
    first = smoke_bundle()
    scenario_id = imported(client, operator_headers, copy.deepcopy(first))
    second = _edited()
    assert push(client, operator_headers, scenario_id, second).status_code == 200
    latest = client.get(f'{BUNDLES}/{scenario_id}/bundle', headers=operator_headers)
    assert latest.status_code == 200, latest.text
    assert latest.headers['cache-control'] == 'private, no-store'
    assert (latest.json()['version'], latest.json()['bundle']) == (2, second)
    assert latest.json()['actor_subject'] == 'operator@cornell.edu'
    original = client.get(f'{BUNDLES}/{scenario_id}/bundle', headers=operator_headers, params={'version': 1})
    assert (original.json()['version'], original.json()['bundle']) == (1, first)
    listed = client.get(f'{BUNDLES}/{scenario_id}/revisions', headers=operator_headers)
    assert listed.status_code == 200, listed.text
    assert [(item['version'], item['reverted_from_version']) for item in listed.json()['items']] == [(1, None), (2, None)]
    assert 'bundle' not in listed.json()['items'][0]
    missing = client.get(f'{BUNDLES}/{scenario_id}/bundle', headers=operator_headers, params={'version': 9})
    assert (missing.status_code, missing.json()['error_code']) == (404, 'scenario_revision_not_found')
    assert missing.headers['cache-control'] == 'private, no-store'
    assert operator_outcomes('scenario_bundle_export') == ['success', 'success', 'denied']
    assert operator_outcomes('scenario_bundle_revisions_read') == ['success']


def test_export_keeps_material_order_and_runtime_keeps_the_same_order(client, operator_headers, bundle_library):
    bundle = smoke_bundle()
    # File order sets material order; these files sort in reverse title order.
    bundle['materials']['attempt_1'].reverse()
    for index, item in enumerate(bundle['materials']['attempt_1']):
        item['file'] = f'{index:02d}_{item["file"]}'
    scenario_id = imported(client, operator_headers, copy.deepcopy(bundle))
    exported = client.get(f'{BUNDLES}/{scenario_id}/bundle', headers=operator_headers).json()['bundle']
    assert [item['id'] for item in exported['materials']['attempt_1']] == [
        item['id'] for item in bundle['materials']['attempt_1']]
    from app.db.session import SessionLocal
    from app.models.instruments import SourcePackModel
    with SessionLocal() as db:
        pack = db.get(SourcePackModel, family_row(scenario_id).flow_config['attempts'][0]['source_pack_id'])
        assert [item['id'] for item in pack.materials] == [item['id'] for item in bundle['materials']['attempt_1']]


def test_revert_pushes_a_stored_revision_as_a_new_one(client, operator_headers, bundle_library):
    scenario_id = imported(client, operator_headers)
    assert push(client, operator_headers, scenario_id, _edited()).status_code == 200
    path = f'{BUNDLES}/{scenario_id}/revert'
    dry = client.post(path, headers=operator_headers, json={'version': 1, 'expected_version': 2, 'dry_run': True})
    assert (dry.status_code, dry.json()['applied'], dry.json()['version']) == (200, False, 3)
    reverted = client.post(path, headers=operator_headers, json={'version': 1, 'expected_version': 2})
    assert reverted.status_code == 200, reverted.text
    assert (reverted.json()['applied'], reverted.json()['version'], reverted.json()['diff']) == (True, 3, dry.json()['diff'])
    history = revisions(scenario_id)
    assert [(r.version, r.reverted_from_version) for r in history] == [(1, None), (2, None), (3, 1)]
    assert history[2].digest == history[0].digest and history[2].bundle == history[0].bundle
    assert 'CS-12' not in str(family_row(scenario_id).variants) + str(history[2].bundle)
    unknown = client.post(path, headers=operator_headers, json={'version': 7, 'expected_version': 3})
    assert (unknown.status_code, unknown.json()['error_code']) == (404, 'scenario_revision_not_found')
    same = client.post(path, headers=operator_headers, json={'version': 3, 'expected_version': 3})
    assert (same.json()['unchanged'], same.json()['version']) == (True, 3)
    assert operator_outcomes('scenario_bundle_revert') == ['success', 'denied']


def _store_revision(scenario_id, version, bundle):
    from sqlalchemy import update
    from app.db.session import SessionLocal
    from app.models.assessments import ScenarioRevisionModel
    from app.services.scenario_bundle_rules import canonical_bytes, digest

    with SessionLocal.begin() as db:
        db.execute(update(ScenarioRevisionModel).where(ScenarioRevisionModel.task_family_id == scenario_id,
            ScenarioRevisionModel.version == version).values(bundle=canonical_bytes(bundle).decode('utf-8'),
                                                             digest=digest(bundle)))
    return digest(bundle)


@pytest.mark.parametrize('accent', ['legacy_red', 'unknown'])
def test_revert_rebuilds_a_stored_revision_with_a_document_accent(
    client, operator_headers, bundle_library, accent, monkeypatch,
):
    from test_document_look import ACME_LOOK

    monkeypatch.setenv("AIW_LEGACY_DOCUMENT_ACCENT", "legacy_red")
    scenario_id = imported(client, operator_headers)
    assert push(client, operator_headers, scenario_id, _edited()).status_code == 200
    stored = smoke_bundle()
    stored['manifest']['flow_config']['document_accent'] = accent
    stored['manifest']['flow_config'].pop('scoring_protocol', None)
    stored['manifest']['flow_config'].pop('allow_single_attempt', None)
    stored_digest = _store_revision(scenario_id, 1, stored)
    path = f'{BUNDLES}/{scenario_id}/revert'
    dry = client.post(path, headers=operator_headers, json={'version': 1, 'expected_version': 2, 'dry_run': True})
    reverted = client.post(path, headers=operator_headers, json={'version': 1, 'expected_version': 2})
    if accent == 'unknown':
        for response in (dry, reverted):
            assert (response.status_code, response.json()['error_code']) == (422, 'bundle_invalid'), response.text
            assert 'look_value:document_accent' in response.json()['detail']
        assert [row.version for row in revisions(scenario_id)] == [1, 2]
        return
    for response in (dry, reverted):
        assert response.status_code == 200, response.text
        assert response.json()['version'] == 3 and response.json()['digest'] == stored_digest
    assert not dry.json()['applied'] and reverted.json()['applied']
    flow = family_row(scenario_id).flow_config
    assert flow['look'] == ACME_LOOK and 'document_accent' not in flow
    assert flow['scoring_protocol'] == 'steps_v1' and flow['allow_single_attempt'] is False
    history = revisions(scenario_id)
    assert history[2].reverted_from_version == 1
    assert json.loads(history[2].bundle) == stored
    authored = copy.deepcopy(stored)
    material(authored, 'escalation_queue')['content'] += '\n'
    pushed = push(client, operator_headers, scenario_id, authored, expected_version=3)
    assert (pushed.status_code, pushed.json()['error_code']) == (422, 'bundle_invalid'), pushed.text
    assert 'use flow_config.look' in pushed.json()['detail']


def test_revert_rebuilds_a_stored_revision_that_holds_an_ignored_flow_key(client, operator_headers, bundle_library):
    scenario_id = imported(client, operator_headers)
    assert push(client, operator_headers, scenario_id, _edited()).status_code == 200
    # Revision 1 as stored before the unknown flow key check, when the flow models ignored scoring_mode.
    stored = smoke_bundle()
    stored['manifest']['flow_config']['scoring_mode'] = 'moves_v2'
    stored_digest = _store_revision(scenario_id, 1, stored)

    pushed = push(client, operator_headers, scenario_id, stored, expected_version=2)
    assert (pushed.status_code, pushed.json()['error_code']) == (422, 'bundle_invalid')
    assert pushed.json()['detail'].startswith('flow_config has unknown keys: scoring_mode; known keys: ')
    path = f'{BUNDLES}/{scenario_id}/revert'
    reverted = client.post(path, headers=operator_headers, json={'version': 1, 'expected_version': 2})
    assert reverted.status_code == 200, reverted.text
    assert (reverted.json()['applied'], reverted.json()['version'], reverted.json()['digest']) == (True, 3, stored_digest)
    assert revisions(scenario_id)[2].digest == stored_digest
    assert 'scoring_mode' not in family_row(scenario_id).flow_config

    # A revert skips only the unknown key check: a stored attempt that sets a server-assigned id is still refused.
    invalid = _edited()
    invalid['manifest']['flow_config']['scoring_mode'] = 'moves_v2'
    invalid['manifest']['flow_config']['attempts'][0]['rubric_id'] = '00000000-0000-4000-8000-000000000001'
    _store_revision(scenario_id, 2, invalid)
    refused = client.post(path, headers=operator_headers, json={'version': 2, 'expected_version': 3})
    assert (refused.status_code, refused.json()['error_code']) == (422, 'bundle_invalid')
    assert refused.json()['detail'].startswith('flow_config attempts must not set task_variant_id, source_pack_id or rubric_id')
    assert [row.version for row in revisions(scenario_id)] == [1, 2, 3]


@pytest.mark.parametrize(('key', 'value'), [
    ('model_override', 'retired-model'), ('reasoning_effort', 'high'), ('thinking_budget_tokens', 1024)])
def test_only_a_revert_accepts_a_retired_model_setting(client, operator_headers, bundle_library, key, value):
    scenario_id = imported(client, operator_headers)
    assert push(client, operator_headers, scenario_id, _edited()).status_code == 200
    stored = smoke_bundle()
    stored['manifest'][key] = value
    stored_digest = _store_revision(scenario_id, 1, stored)

    pushed = push(client, operator_headers, scenario_id, stored, expected_version=2)
    assert (pushed.status_code, pushed.json()['error_code']) == (422, 'bundle_invalid'), pushed.text
    reverted = client.post(f'{BUNDLES}/{scenario_id}/revert', headers=operator_headers,
                           json={'version': 1, 'expected_version': 2})
    assert reverted.status_code == 200, reverted.text
    assert (reverted.json()['version'], reverted.json()['digest']) == (3, stored_digest)


def test_revert_refuses_a_stored_revision_without_a_scoring_section(client, operator_headers, bundle_library):
    scenario_id = imported(client, operator_headers)
    assert push(client, operator_headers, scenario_id, _edited()).status_code == 200
    # Revision 1 as stored before a bundle needed its scoring section.
    stored = smoke_bundle()
    del stored['scoring']
    _store_revision(scenario_id, 1, stored)
    family = family_row(scenario_id)
    path = f'{BUNDLES}/{scenario_id}/revert'
    for dry_run in (True, False):
        refused = client.post(path, headers=operator_headers, json={'version': 1, 'expected_version': 2, 'dry_run': dry_run})
        assert (refused.status_code, refused.json()['error_code'], refused.json()['detail']) == (
            422, 'scoring_unit_required', 'scoring_unit_required'), refused.text
    assert [row.version for row in revisions(scenario_id)] == [1, 2]
    assert (family_row(scenario_id).version, family_row(scenario_id).scoring_config) == (family.version, family.scoring_config)


@pytest.mark.parametrize('protocol', [protocol for protocol in RETIRED if protocol is not None], ids=label)
def test_revert_refuses_a_stored_revision_on_a_retired_protocol(client, operator_headers, bundle_library, protocol):
    # The stored-read flow model takes any string, so an unknown value reaches the scoring unit check too.
    scenario_id = imported(client, operator_headers)
    assert push(client, operator_headers, scenario_id, _edited()).status_code == 200
    stored = smoke_bundle()
    stored['manifest']['flow_config'].pop('scoring_binding')
    stored['manifest']['flow_config']['scoring_protocol'] = protocol
    _store_revision(scenario_id, 1, stored)
    path = f'{BUNDLES}/{scenario_id}/revert'
    refused = client.post(path, headers=operator_headers, json={'version': 1, 'expected_version': 2})
    assert (refused.status_code, refused.json()['error_code'], refused.json()['detail']) == (
        422, 'scoring_protocol_retired', f'scoring_protocol_retired:{protocol}'), refused.text
    assert [row.version for row in revisions(scenario_id)] == [1, 2]


def _routes(scenario_id):
    body = {'expected_version': 1, 'bundle': smoke_bundle()}
    return [
        ('post', f'{BUNDLES}/import', {'slug': 'x', 'availability': 'all', 'bundle': smoke_bundle()}),
        ('get', f'{BUNDLES}/{scenario_id}/bundle', None),
        ('get', f'{BUNDLES}/{scenario_id}/revisions', None),
        ('post', f'{BUNDLES}/{scenario_id}/push', body),
        ('post', f'{BUNDLES}/{scenario_id}/revert', {'version': 1, 'expected_version': 1}),
    ]


@pytest.mark.parametrize('principal', ['anonymous', 'library_staff', 'other_tenant_staff'])
def test_bundle_routes_refuse_everyone_but_the_operator(client, operator_headers, admin_headers, bundle_library,
                                                        principal):
    from app.core.security import issue_access_token
    from app.services.org_directory import ensure_membership, ensure_user
    from test_ws23_organizations import create_org

    scenario_id = imported(client, operator_headers)
    headers = {'anonymous': {}, 'library_staff': admin_headers}.get(principal)
    if headers is None:
        org = create_org(client, operator_headers)['organization_id']
        ensure_user('admin_other', email='admin_other@fixtures.test')
        ensure_membership(organization_id=org, user_id='admin_other', role='admin')
        token = issue_access_token(role='admin', user_id='admin_other', tenant_id=org).access_token
        headers = {'Authorization': f'Bearer {token}'}
    for method, path, body in _routes(scenario_id):
        response = getattr(client, method)(path, headers={**headers, 'Idempotency-Key': 'k'},
                                           **({'json': body} if body else {}))
        assert response.status_code in (401, 403), (path, response.status_code)
    assert len(revisions(scenario_id)) == 1
    assert family_row(scenario_id).version == 1


def test_operator_api_key_can_pull_and_push(client, operator_headers, bundle_library):
    # The CLI runs on an operator API key; bundle routes return no credential, so they accept one.
    created = client.post('/v1/operator/api-keys', headers=operator_headers, json={'label': 'bundles'})
    assert created.status_code == 201, created.text
    key = {'Authorization': f"Bearer {created.json()['key']}"}
    scenario_id = imported(client, key)
    assert client.get(f'{BUNDLES}/{scenario_id}/bundle', headers=key).status_code == 200
    assert push(client, key, scenario_id, _edited()).status_code == 200
    assert operator_outcomes('scenario_bundle_push') == ['success']
    assert operator_outcomes('operator_api_key_use') == ['success'] * 3
