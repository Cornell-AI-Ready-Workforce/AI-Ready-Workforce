import json

import pytest

from scenario_bundle_fixtures import (BUNDLES, bundle_library, family_row, import_bundle, imported, operator_outcomes,
    revisions, smoke_bundle)

__all__ = ['bundle_library']


def _packs(family):
    from app.db.session import SessionLocal
    from app.models.instruments import SourcePackModel

    with SessionLocal() as db:
        return [db.get(SourcePackModel, attempt['source_pack_id']) for attempt in family.flow_config['attempts']]


def test_import_publishes_registers_and_records_revision_one(client, operator_headers, bundle_library):
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.assessments import ScenarioRegistrationModel
    from app.models.events import AuditLogModel
    from app.models.memory import MemoryEntryModel

    bundle = smoke_bundle()
    response = import_bundle(client, operator_headers, bundle)
    assert response.status_code == 201, response.text
    assert response.headers['cache-control'] == 'private, no-store'
    body = response.json()
    assert (body['slug'], body['status'], body['version']) == ('bundle-smoke', 'published', 1)
    family = family_row(body['scenario_id'])
    assert (family.tenant_id, family.status, family.template_lifecycle_status, family.version) == (
        bundle_library, 'published', 'active', 1)
    marker = family.generation_diagnostics['scenario_bundle']
    assert marker == {'tenant_id': bundle_library, 'version': 1, 'digest': body['digest']}
    assert family.generation_diagnostics['source_pack_origin'] == 'authored_manifest'
    assert family.generation_diagnostics['review_decision'] == 'approve'
    assert family.governance_policy['integrity_ai_accommodation_policy'] == (
        bundle['publish']['governance_policy']['integrity_ai_accommodation_policy'])
    [pack] = _packs(family)
    assert (pack.status, pack.approved_by) == ('approved', 'operator@cornell.edu')
    assert [item['id'] for item in pack.materials] == [item['id'] for item in bundle['materials']['attempt_1']]
    [revision] = revisions(body['scenario_id'])
    assert (revision.version, revision.digest, revision.import_idempotency_key) == (1, body['digest'], 'import-1')
    assert json.loads(revision.bundle) == bundle
    with SessionLocal() as db:
        registration = db.get(ScenarioRegistrationModel, body['scenario_id'])
        assert (registration.slug, registration.availability, registration.library_tenant_id) == (
            'bundle-smoke', 'all', bundle_library)
        actions = db.scalars(select(AuditLogModel.action).where(AuditLogModel.resource_id == body['scenario_id'])).all()
        assert 'scenario_bundle_import' in actions
        projected = {row.source_entity_type for row in db.scalars(select(MemoryEntryModel).where(
            MemoryEntryModel.tenant_id == bundle_library))}
    assert {'business_context_pack', 'case_spec', 'task_family', 'rubric'} <= projected
    assert operator_outcomes('scenario_bundle_import') == ['success']
    assert operator_outcomes('scenario_register') == ['success']
    listed = client.get(f"/v1/operator/scenarios/{body['scenario_id']}", headers=operator_headers).json()
    assert (listed['status'], listed['slug']) == ('published', 'bundle-smoke')


def test_import_without_publish_creates_a_draft(client, operator_headers, bundle_library):
    response = import_bundle(client, operator_headers, smoke_bundle(published=False))
    assert response.status_code == 201, response.text
    assert response.json()['status'] == 'draft'
    family = family_row(response.json()['scenario_id'])
    assert (family.status, family.template_lifecycle_status) == ('generated', 'draft')
    assert 'review_decision' not in family.generation_diagnostics
    assert [pack.status for pack in _packs(family)] == ['draft']


def test_import_replays_by_key_and_fingerprints_the_whole_request(client, operator_headers, bundle_library):
    from test_ws23_organizations import create_org

    org = create_org(client, operator_headers)
    first = import_bundle(client, operator_headers)
    assert first.status_code == 201, first.text
    replay = import_bundle(client, operator_headers)
    assert replay.status_code == 200, replay.text
    assert replay.json() == first.json()
    assert len(revisions(first.json()['scenario_id'])) == 1
    changed_bundle = smoke_bundle()
    changed_bundle['manifest']['name'] = 'Another scenario'
    for variant in ({'slug': 'other-slug'}, {'bundle': changed_bundle}, {'availability': 'restricted',
                                                                         'organization_id': org['organization_id']}):
        bundle = variant.pop('bundle', None)
        reused = import_bundle(client, operator_headers, bundle, **variant)
        assert reused.status_code == 409, reused.text
        assert reused.json()['error_code'] == 'idempotency_key_reused'
    assert operator_outcomes('scenario_bundle_import') == ['success', 'success', 'denied', 'denied', 'denied']


def test_import_refuses_taken_slug_and_library_restriction(client, operator_headers, bundle_library):
    imported(client, operator_headers)
    taken = import_bundle(client, operator_headers, key='import-2')
    assert taken.status_code == 409, taken.text
    assert taken.json()['error_code'] == 'scenario_slug_taken'
    restricted = import_bundle(client, operator_headers, key='import-3', slug='own', availability='restricted',
                               organization_id=bundle_library)
    assert restricted.status_code == 409, restricted.text
    assert restricted.json()['error_code'] == 'scenario_unavailable'


def test_import_rejects_swapped_rubrics_and_server_owned_ids(client, operator_headers, bundle_library):
    bundle = smoke_bundle()
    bundle['manifest']['flow_config']['attempts'][0]['rubric_behavior'] = 'swapped'
    swapped = import_bundle(client, operator_headers, bundle)
    assert swapped.status_code == 422, swapped.text
    assert swapped.json()['error_code'] == 'swapped_rubric_unsupported'
    bundle = smoke_bundle()
    bundle['manifest']['flow_config']['attempts'][0]['source_pack_id'] = '00000000-0000-0000-0000-000000000001'
    owned = import_bundle(client, operator_headers, bundle, key='import-2')
    assert owned.status_code == 422, owned.text
    assert 'server assigns them' in owned.json()['detail']


def test_import_reports_authoring_errors(client, operator_headers, bundle_library):
    bundle = smoke_bundle()
    bundle['materials']['attempt_1'] = [item for item in bundle['materials']['attempt_1'] if item['id'] != 'refund_policy']
    missing = import_bundle(client, operator_headers, bundle)
    assert missing.status_code == 422, missing.text
    assert missing.json()['detail'] == 'manifest material name not found: refund_policy.md (attempt: attempt_1)'
    bundle = smoke_bundle()
    bundle['materials']['attempt_2'] = bundle['materials']['attempt_1']
    extra = import_bundle(client, operator_headers, bundle, key='import-2')
    assert extra.status_code == 422, extra.text
    assert 'must exactly match the family flow' in extra.json()['detail']
    bundle = smoke_bundle()
    bundle['publish']['governance_policy'] = None
    unpublishable = import_bundle(client, operator_headers, bundle, key='import-3')
    assert unpublishable.status_code == 422, unpublishable.text
    assert unpublishable.json()['error_code'] == 'publication_invalid'
    from sqlalchemy import func, select
    from app.db.session import SessionLocal
    from app.models.instruments import TaskFamilyModel
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(TaskFamilyModel)) == 0


def _raw(client, operator_headers, body: bytes):
    return client.post(f'{BUNDLES}/import', content=body,
                       headers={**operator_headers, 'Idempotency-Key': 'raw', 'Content-Type': 'application/json'})


def test_import_body_limit_is_two_mebibytes(client, operator_headers, bundle_library):
    from app.api.v1.endpoints.scenario_library_bundles import MAX_BUNDLE_BYTES

    bundle = smoke_bundle()
    template = {'slug': 'Not A Slug', 'availability': 'all', 'bundle': bundle}
    base = len(json.dumps(template).encode())
    bundle['materials']['attempt_1'][0]['content'] += 'x' * (MAX_BUNDLE_BYTES - base)
    at_limit = json.dumps(template).encode()
    assert len(at_limit) == MAX_BUNDLE_BYTES
    accepted = _raw(client, operator_headers, at_limit)
    assert accepted.status_code == 422, accepted.text
    assert accepted.json()['error_code'] == 'validation_error'
    over = _raw(client, operator_headers, at_limit[:-1] + b' }')
    assert over.status_code == 413, over.text
    assert over.json()['error_code'] == 'bundle_too_large'
    assert over.headers['cache-control'] == 'private, no-store'


def test_import_rejects_text_that_is_not_utf8(client, operator_headers, bundle_library):
    invalid = _raw(client, operator_headers, b'{"slug": "a\xff"}')
    assert invalid.status_code == 422, invalid.text
    assert invalid.json()['error_code'] == 'bundle_not_utf8'
    bundle = json.dumps({'slug': 'surrogate', 'availability': 'all', 'bundle': smoke_bundle()})
    surrogate = _raw(client, operator_headers, bundle.replace('CS-10', '\\ud800', 1).encode())
    assert surrogate.status_code == 422, surrogate.text
    assert surrogate.json()['error_code'] == 'bundle_invalid'
    assert surrogate.json()['detail'] == 'Bundle text must be valid UTF-8 (no lone surrogate code points).'


def test_import_stops_reading_a_chunked_body_at_the_limit(client):
    import anyio

    from app.api.v1.endpoints.scenario_library_bundles import MAX_BUNDLE_BYTES
    from app.main import app

    chunk, sent, messages = b'x' * 65536, [0], []

    async def receive():
        # No Content-Length; the stream ends only at four times the limit.
        sent[0] += len(chunk)
        return {'type': 'http.request', 'body': chunk, 'more_body': sent[0] < 4 * MAX_BUNDLE_BYTES}

    async def send(message):
        messages.append(message)

    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'POST', 'scheme': 'http',
             'path': f'{BUNDLES}/import', 'raw_path': f'{BUNDLES}/import'.encode(), 'query_string': b'',
             'root_path': '', 'headers': [(b'host', b'testserver'), (b'content-type', b'application/json'),
                                          (b'transfer-encoding', b'chunked')],
             'client': ('testclient', 50000), 'server': ('testserver', 80)}
    anyio.run(app, scope, receive, send)
    start = next(message for message in messages if message['type'] == 'http.response.start')
    body = b''.join(message.get('body', b'') for message in messages if message['type'] == 'http.response.body')
    assert (start['status'], json.loads(body)['error_code']) == (413, 'bundle_too_large')
    assert MAX_BUNDLE_BYTES < sent[0] <= MAX_BUNDLE_BYTES + len(chunk)


def _rows() -> dict:
    from sqlalchemy import func, select
    from app.db.session import SessionLocal
    from app.models.assessments import ScenarioRegistrationModel, ScenarioRevisionModel
    from app.models.events import AuditLogModel
    from app.models.instruments import CaseSpecModel, SourcePackModel, TaskFamilyModel
    from app.models.memory import MemoryEntryModel

    models = (ScenarioRegistrationModel, ScenarioRevisionModel, AuditLogModel, CaseSpecModel, SourcePackModel,
              TaskFamilyModel, MemoryEntryModel)
    with SessionLocal() as db:
        return {model.__tablename__: db.scalar(select(func.count()).select_from(model)) for model in models}


def test_import_dry_run_predicts_the_import_and_creates_nothing(client, operator_headers, bundle_library):
    empty = _rows()
    planned = import_bundle(client, operator_headers, dry_run=True)
    assert planned.status_code == 200, planned.text
    plan = planned.json()
    assert {**plan, 'digest': None} == {'scenario_id': None, 'slug': 'bundle-smoke', 'status': 'published',
                                         'version': 1, 'digest': None, 'dry_run': True}
    assert _rows() == empty
    assert operator_outcomes('scenario_bundle_import') == []
    # The dry run kept no idempotency record, and its key and body import the same bundle.
    created = import_bundle(client, operator_headers)
    assert created.status_code == 201, created.text
    assert (created.json()['digest'], created.json()['dry_run']) == (plan['digest'], False)
    after = _rows()
    replay = import_bundle(client, operator_headers, dry_run=True)
    assert replay.status_code == 200, replay.text
    assert replay.json() == {**created.json(), 'dry_run': True}
    taken = import_bundle(client, operator_headers, key='import-2', dry_run=True)
    assert (taken.status_code, taken.json()['error_code']) == (409, 'scenario_slug_taken')
    assert _rows() == after
    assert operator_outcomes('scenario_bundle_import') == ['success', 'denied']
    assert operator_outcomes('scenario_register') == ['success']


def test_import_dry_run_neither_reads_nor_writes_another_tenant(client, operator_headers, admin_headers, bundle_library):
    from sqlalchemy import update
    from app.db.session import SessionLocal
    from app.models.organizations import OrganizationModel
    from app.services.org_directory import ensure_organization

    ensure_organization('tenant_b')

    def make_library(tenant_id):
        with SessionLocal.begin() as db:
            db.execute(update(OrganizationModel).values(is_scenario_library=False))
            db.flush()
            db.execute(update(OrganizationModel).where(OrganizationModel.id == tenant_id).values(is_scenario_library=True))

    make_library('tenant_b')
    other = imported(client, operator_headers)
    make_library(bundle_library)
    before = _rows()
    # tenant_b holds this key for another slug; the library tenant's dry run must not see it as a reused key.
    planned = import_bundle(client, operator_headers, slug='bundle-library', dry_run=True)
    assert planned.status_code == 200, planned.text
    assert (planned.json()['scenario_id'], planned.json()['dry_run']) == (None, True)
    assert family_row(other).tenant_id == 'tenant_b'
    refused = import_bundle(client, admin_headers, slug='bundle-library', key='import-2', dry_run=True)
    assert refused.status_code == 403, refused.text
    assert _rows() == before


def test_import_refuses_html_v1_with_materials_that_need_conversion(client, operator_headers, bundle_library):
    bundle = smoke_bundle()
    bundle['manifest']['flow_config']['material_formats'] = 'html_v1'
    for dry_run in (True, False):
        refused = import_bundle(client, operator_headers, bundle, dry_run=dry_run)
        assert refused.status_code == 422, refused.text
        assert refused.json()['error_code'] == 'bundle_invalid'
        assert refused.json()['detail'] == ('material_formats html_v1 requires HTML materials; convert the material or '
                                            'set material_formats: as_authored: materials/attempt_1/refund_policy')
    assert _rows()['task_families'] == 0
    bundle['manifest']['flow_config']['material_formats'] = 'as_authored'
    assert import_bundle(client, operator_headers, bundle, dry_run=True).status_code == 200


@pytest.mark.parametrize("marker", ["full", " SUMMARY "])
def test_import_refuses_html_v1_with_markdown_under_a_scoring_access_marker(client, operator_headers, bundle_library,
                                                                             marker):
    bundle = smoke_bundle()
    bundle['manifest']['flow_config']['material_formats'] = 'html_v1'
    for material in bundle['materials']['attempt_1']:
        if material['metadata'].get('artifact_type') == 'md':
            material['metadata']['content_mode'] = marker
    refused = import_bundle(client, operator_headers, bundle, dry_run=True)
    assert refused.status_code == 422, refused.text
    assert refused.json()['detail'].endswith(': materials/attempt_1/refund_policy')


@pytest.mark.parametrize("services", [["lunch"], "lunch", [], "", False, 0, None])
def test_import_refuses_a_price_catalog_whose_services_are_not_a_mapping(client, operator_headers, bundle_library,
                                                                         services):
    bundle = smoke_bundle()
    key = next(material for material in bundle['materials']['attempt_1'] if material['id'] == 'hidden_ground_truth')
    key['metadata']['price_catalog'] = {'version': '1.1.0', 'services': services}
    refused = import_bundle(client, operator_headers, bundle, dry_run=True)
    assert refused.status_code == 422, refused.text
    assert (refused.json()['error_code'], refused.json()['detail']) == (
        'publication_invalid', 'price_catalog_services_invalid:attempt_1')


def test_import_refuses_unknown_flow_config_keys(client, operator_headers, bundle_library):
    from app.schemas.task_families import TaskFamilyFlowConfig

    for where, key, expected in (('flow', 'scoring_mode', 'flow_config has unknown keys: scoring_mode; known keys: '),
                                 ('attempt', 'rubric', 'flow_config attempts[0] has unknown keys: rubric; known keys: ')):
        bundle = smoke_bundle()
        flow = bundle['manifest']['flow_config']
        (flow if where == 'flow' else flow['attempts'][0])[key] = 'x'
        for dry_run in (True, False):
            refused = import_bundle(client, operator_headers, bundle, dry_run=dry_run)
            assert refused.status_code == 422, refused.text
            assert refused.json()['error_code'] == 'bundle_invalid'
            assert refused.json()['detail'].startswith(expected)
    assert _rows()['task_families'] == 0
    # Stored family rows keep loading: only the bundle boundary refuses unknown keys.
    stored = TaskFamilyFlowConfig.model_validate({**smoke_bundle()['manifest']['flow_config'], 'retired_key': True})
    assert stored.attempts[0].key == 'attempt_1'
