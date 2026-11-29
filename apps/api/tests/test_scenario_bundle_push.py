import copy

import pytest
from family_unit import bind_flow_config

from scenario_bundle_fixtures import (bundle_library, family_row, imported, material, operator_outcomes, push,
    revisions, smoke_bundle, two_attempt_bundle)
from test_ws23_scenarios import scenario_library

__all__ = ['bundle_library', 'scenario_library']


def _changed(bundle=None, text='CS-12'):
    bundle = copy.deepcopy(bundle or smoke_bundle())
    queue = material(bundle, 'escalation_queue')
    queue['content'] = queue['content'].replace('CS-10', text)
    return bundle


def test_push_applies_a_new_revision_and_keeps_variant_ids(client, operator_headers, bundle_library):
    scenario_id = imported(client, operator_headers)
    before = family_row(scenario_id)
    bundle = _changed()
    bundle['manifest']['authored_content']['attempts']['attempt_1']['variants'][0]['prompt'] += ' Name the owner.'
    response = push(client, operator_headers, scenario_id, bundle)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body['applied'], body['unchanged'], body['from_version'], body['version'], body['status']) == (
        True, False, 1, 2, 'published')
    assert {'section': 'materials', 'path': 'attempt_1/escalation_queue', 'change': 'changed'} in body['diff']
    assert {'section': 'manifest', 'path': 'authored_content', 'change': 'changed'} in body['diff']
    assert 'CS-12' not in response.text and 'Name the owner' not in response.text
    after = family_row(scenario_id)
    assert (after.version, after.status, after.template_lifecycle_status) == (2, 'published', 'active')
    assert [v['id'] for v in after.variants] == [v['id'] for v in before.variants]
    assert after.variants[0]['prompt'].endswith('Name the owner.')
    assert after.flow_config['attempts'][0]['source_pack_id'] == before.flow_config['attempts'][0]['source_pack_id']
    assert (after.case_id, after.rubric_id) == (before.case_id, before.rubric_id)
    assert after.generation_diagnostics['scenario_bundle']['version'] == 2
    assert [r.version for r in revisions(scenario_id)] == [1, 2]
    assert operator_outcomes('scenario_bundle_push') == ['success']


def test_push_refuses_a_stale_version(client, operator_headers, bundle_library):
    scenario_id = imported(client, operator_headers)
    assert push(client, operator_headers, scenario_id, _changed()).status_code == 200
    stale = push(client, operator_headers, scenario_id, _changed(text='CS-13'))
    assert stale.status_code == 409, stale.text
    assert (stale.json()['error_code'], stale.json()['current_version']) == ('stale_version', 2)
    assert operator_outcomes('scenario_bundle_push') == ['success', 'denied']


def test_unchanged_and_dry_run_pushes_write_no_content(client, operator_headers, bundle_library):
    scenario_id = imported(client, operator_headers)
    unchanged = push(client, operator_headers, scenario_id, smoke_bundle())
    assert unchanged.status_code == 200, unchanged.text
    assert (unchanged.json()['unchanged'], unchanged.json()['applied'], unchanged.json()['version']) == (True, False, 1)
    dry = push(client, operator_headers, scenario_id, _changed(), dry_run=True)
    assert dry.status_code == 200, dry.text
    assert (dry.json()['applied'], dry.json()['dry_run'], dry.json()['version']) == (False, True, 2)
    assert family_row(scenario_id).version == 1
    assert len(revisions(scenario_id)) == 1
    assert operator_outcomes('scenario_bundle_push') == []
    applied = push(client, operator_headers, scenario_id, _changed())
    assert applied.json()['diff'] == dry.json()['diff']
    assert operator_outcomes('scenario_bundle_push') == ['success']
    assert applied.json()['digest'] == dry.json()['digest']


def test_draft_push_then_publish_then_no_unpublish(client, operator_headers, bundle_library):
    scenario_id = imported(client, operator_headers, smoke_bundle(published=False))
    draft = push(client, operator_headers, scenario_id, _changed(smoke_bundle(published=False)))
    assert draft.status_code == 200, draft.text
    assert (draft.json()['status'], family_row(scenario_id).status) == ('draft', 'generated')
    published = push(client, operator_headers, scenario_id, _changed(), expected_version=2)
    assert published.status_code == 200, published.text
    assert {'section': 'publish', 'path': '', 'change': 'added'} in published.json()['diff']
    assert family_row(scenario_id).status == 'published'
    unpublish = push(client, operator_headers, scenario_id, smoke_bundle(published=False), expected_version=3)
    assert unpublish.status_code == 422, unpublish.text
    assert unpublish.json()['error_code'] == 'unpublish_not_supported'


def test_push_can_drop_an_attempt_that_holds_policy_text(client, operator_headers, bundle_library):
    scenario_id = imported(client, operator_headers)
    assert push(client, operator_headers, scenario_id, two_attempt_bundle()).status_code == 200
    response = push(client, operator_headers, scenario_id, smoke_bundle(), expected_version=2)
    assert response.status_code == 200, response.text
    assert (family_row(scenario_id).version, len(revisions(scenario_id))) == (3, 3)


def test_shorter_content_leaves_no_old_memory_chunks(client, operator_headers, bundle_library):
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.memory import MemoryChunkModel

    def chunk_text():
        with SessionLocal() as db:
            return ' '.join(db.scalars(select(MemoryChunkModel.text_content).where(
                MemoryChunkModel.tenant_id == bundle_library)))

    longer = smoke_bundle()
    longer['manifest']['job_description'] += ''.join(f' Tail rule {n} names ZEBRA{n}.' for n in range(60))
    scenario_id = imported(client, operator_headers, longer)
    assert 'ZEBRA59' in chunk_text()
    assert push(client, operator_headers, scenario_id, smoke_bundle()).status_code == 200
    assert 'ZEBRA' not in chunk_text() and 'Support operations specialists' in chunk_text()


def test_push_refuses_retired_and_missing_scenarios(client, operator_headers, bundle_library):
    scenario_id = imported(client, operator_headers)
    retired = client.post(f'/v1/operator/scenario-library/task-families/{scenario_id}/retire', headers=operator_headers)
    assert retired.status_code == 200, retired.text
    response = push(client, operator_headers, scenario_id, _changed())
    assert (response.status_code, response.json()['error_code']) == (409, 'scenario_retired')
    missing = push(client, operator_headers, '00000000-0000-0000-0000-000000000009', _changed())
    assert missing.status_code == 404, missing.text


def test_push_refuses_a_family_without_revisions(client, operator_headers, scenario_library):
    # Families made before bundles stay on the legacy path; import a new scenario instead.
    response = push(client, operator_headers, scenario_library, _changed())
    assert (response.status_code, response.json()['error_code']) == (409, 'scenario_not_bundle_managed')
    review = client.post(f'/v1/operator/scenario-library/task-families/{scenario_library}/review',
                         headers=operator_headers, json={'decision': 'approve', 'review_note': 'x'})
    assert review.status_code == 400, review.text


def test_push_refuses_to_drop_attempts_that_open_runs_use(client, operator_headers, bundle_library):
    from uuid import UUID
    from app.core.principal_context import PrincipalContext, with_principal
    from app.schemas.contracts import AssessmentRunPolicy
    from app.services.assessment_runs_lifecycle import create_assessment_run

    bundle = two_attempt_bundle()
    scenario_id = imported(client, operator_headers, bundle)
    with with_principal(PrincipalContext(tenant_id=bundle_library, user_id='tester', actor_type='operator')):
        run = create_assessment_run(tenant_id=bundle_library, title='Open run', status_value='active', created_by='tester',
            task_family_id=UUID(scenario_id), attempt_keys=None, policy=AssessmentRunPolicy(
                condition_assignment='fixed', feedback_condition='ai_feedback', improvement_bonus=False))
    single = copy.deepcopy(bundle)
    single['manifest']['flow_config']['attempts'].pop()
    single['manifest']['flow_config']['attempt_mode'] = 'single_attempt'
    single['manifest']['authored_content']['attempts'].pop('attempt_2')
    single['materials'].pop('attempt_2')
    # The unit pins the task count, so the single-attempt bundle carries a task 1 unit.
    single['manifest']['flow_config'], single['scoring'] = bind_flow_config(
        single['manifest']['flow_config'], [single['materials']['attempt_1']])
    response = push(client, operator_headers, scenario_id, single)
    assert response.status_code == 409, response.text
    assert response.json()['error_code'] == 'attempts_in_open_runs'
    assert str(run.id) in response.json()['detail']


def test_legacy_mutations_refuse_bundle_managed_families(client, operator_headers, admin_headers, bundle_library):
    from app.db.session import SessionLocal
    from app.models.instruments import BusinessContextPackModel, CaseSpecModel

    scenario_id = imported(client, operator_headers)
    family = family_row(scenario_id)
    pack_id = family.flow_config['attempts'][0]['source_pack_id']

    def sources():
        with SessionLocal() as db:
            case = db.get(CaseSpecModel, family.case_id)
            context = db.get(BusinessContextPackModel, case.context_pack_id)
            return (case.title, case.context_pack_id, case.updated_at), (context.name, context.status)

    before = sources()
    case_id, context_id = family.case_id, before[0][1]
    library = '/v1/operator/scenario-library'
    calls = [
        client.post(f'{library}/task-families/{scenario_id}/review', headers=operator_headers,
                    json={'decision': 'approve', 'review_note': 'x'}),
        client.post(f'{library}/task-families/{scenario_id}/publish', headers=operator_headers, json={}),
        client.patch(f'{library}/source-packs/{pack_id}', headers=operator_headers, json={'description': 'x'}),
        client.post(f'{library}/source-packs/{pack_id}/approve', headers=operator_headers, json={'review_note': 'x'}),
        client.post(f'/v1/source-packs/{pack_id}/deprecate', headers=admin_headers),
        client.post(f'/v1/task-families/{scenario_id}/lifecycle', headers=admin_headers,
                    json={'template_lifecycle_status': 'deprecated', 'change_reason': 'x'}),
        client.post(f'/v1/task-families/{scenario_id}/activate', headers=admin_headers, json={
            'variant_count': 1, 'flow_config': family.flow_config, 'authored_content': {}, 'source_packs': {},
            'review_note': 'x'}),
        client.patch(f'/v1/cases/{case_id}', headers=admin_headers, json={'title': 'x'}),
        client.post(f'/v1/cases/{case_id}/validate', headers=admin_headers),
        client.patch(f'/v1/business-context/packs/{context_id}', headers=admin_headers, json={'name': 'x'}),
        client.post(f'/v1/business-context/packs/{context_id}/review', headers=admin_headers, json={'review_note': 'x'}),
        client.post(f'/v1/business-context/packs/{context_id}/activate', headers=admin_headers, json={}),
    ]
    for response in calls:
        assert response.status_code == 409, response.text
        assert response.json()['error_code'] == 'scenario_bundle_managed'
    assert family_row(scenario_id).version == 1
    assert sources() == before


def test_failed_operator_audit_rolls_back_the_push(client, operator_headers, bundle_library, monkeypatch):
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.events import AuditLogModel
    from app.models.instruments import SourcePackModel
    from app.models.memory import MemoryChunkModel
    from app.services import scenario_bundles

    scenario_id = imported(client, operator_headers)

    def stored():
        with SessionLocal() as db:
            packs = [db.get(SourcePackModel, attempt['source_pack_id']).materials
                     for attempt in family_row(scenario_id).flow_config['attempts']]
            audits = db.scalars(select(AuditLogModel.action).where(AuditLogModel.tenant_id == bundle_library)).all()
            chunks = db.execute(select(MemoryChunkModel.id, MemoryChunkModel.updated_at).where(
                MemoryChunkModel.tenant_id == bundle_library).order_by(MemoryChunkModel.id)).all()
            return packs, sorted(audits), chunks

    def _fail(*_args, **_kwargs):
        raise RuntimeError('operator audit unavailable')

    before = stored()
    monkeypatch.setattr(scenario_bundles, 'append_operator_audit_in_session', _fail)
    with pytest.raises(RuntimeError, match='operator audit unavailable'):
        push(client, operator_headers, scenario_id, _changed())
    after = family_row(scenario_id)
    assert (after.version, after.generation_diagnostics['scenario_bundle']['version']) == (1, 1)
    packs, audits, chunks = stored()
    assert packs == before[0] and 'CS-12' not in str(packs)
    assert audits == before[1] and 'scenario_bundle_push' not in audits
    assert chunks == before[2] and chunks
    assert len(revisions(scenario_id)) == 1
    assert operator_outcomes('scenario_bundle_push') == ['error']


def test_push_takes_locks_in_the_agreed_order(client, operator_headers, bundle_library):
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    scenario_id = imported(client, operator_headers)
    order: list[str] = []

    def _record(_conn, _cursor, statement, _params, _context, _many):
        text = ' '.join(statement.lower().split())
        if 'pg_advisory_xact_lock(230930' in text:
            order.append('operator_audit')
        elif 'pg_advisory_xact_lock' in text and 'hashtext' in text:
            order.append('tenant_audit')
        elif 'for update' in text:
            order.extend(t for t in ('organizations', 'scenario_registrations', 'task_families')
                         if f'from {t} ' in text + ' ')

    event.listen(Engine, 'before_cursor_execute', _record)
    try:
        response = push(client, operator_headers, scenario_id, _changed())
    finally:
        event.remove(Engine, 'before_cursor_execute', _record)
    assert response.status_code == 200, response.text
    first = list(dict.fromkeys(order))
    assert first == ['organizations', 'scenario_registrations', 'task_families', 'tenant_audit', 'operator_audit']
