from pydantic import TypeAdapter, ValidationError
from pathlib import Path
import json
from uuid import UUID, uuid4
import pytest

from helpers import create_frozen_session
from app.services.candidate_workspace import workspace_service
from app.core.deck_html import canonicalize_deck, flatten_text, parse_deck
from app.repositories.runtime import session_repository


@pytest.fixture
def saved_deck(client):
    session = create_frozen_session(status='active', policy={
        'raw_content_opt_in': False, 'direct_edit_capability_version': '1.0',
        'assistant_mode': 'assessment_ai_assisted',
    })
    return workspace_service.create_artifact(
        session_id=str(session.id), artifact_type='html', title='Deck',
        content=(Path(__file__).parents[1] / 'fixtures/deck_v1/template.html').read_text(),
        created_by_actor='system', metadata={'content_mode': 'deck_html_v1', 'path': 'deck.html'},
    )


def save(client, headers, artifact, ops, **extra):
    return client.post(
        f"/v1/sessions/{artifact['session_id']}/workspace/artifacts/{artifact['artifact_id']}/revisions",
        headers=headers, json={'base_revision_id': artifact['latest_revision_id'], 'ops': ops, **extra},
    )


def test_deck_transactions_apply_each_op_and_emit_content_free_evidence(client, candidate_headers, saved_deck):
    ops = [
        {'kind': 'set_text', 'id': 's1-title', 'html': 'Private <strong>plan</strong>', 'expected_text': ''},
        {'kind': 'set_font', 'id': 's1-title', 'family': '--deck-font-serif', 'size': '--deck-size-lg'},
        {'kind': 'insert_sibling', 'after_id': 's2-b1', 'new_id': 's2-b2', 'html': 'Private next action'},
        {'kind': 'delete_element', 'id': 's2-b1'},
    ]
    response = save(client, candidate_headers, saved_deck, ops)
    assert response.status_code == 201, response.text
    artifact = response.json()['artifact']
    revision = artifact['latest_revision']
    assert revision['parent_revision_id'] == saved_deck['latest_revision_id']
    assert revision['created_by_actor'] == 'candidate'
    assert canonicalize_deck(revision['content']).decode() == revision['content']
    root = parse_deck(revision['content'])
    title = root.xpath('//*[@data-id="s1-title"]')[0]
    assert flatten_text(title) == 'Private plan'
    assert title.get('style') == 'font-family:var(--deck-font-serif);font-size:var(--deck-size-lg)'
    assert not root.xpath('//*[@data-id="s2-b1"]')
    assert flatten_text(root.xpath('//*[@data-id="s2-b2"]')[0]) == 'Private next action'
    event = next(e for e in session_repository.list_events(saved_deck['session_id'])
                 if e['event_type'] == 'artifact_revision_saved')
    payload = event['payload']
    assert payload['format'] == 'deck_html_v1'
    assert payload['op_kinds'] == ['set_text', 'set_font', 'insert_sibling', 'delete_element']
    assert payload['element_ids'] == ['s1-title', 's2-b1', 's2-b2']
    assert 'Private' not in json.dumps(payload)
    assert not {'content', 'text', 'html', 'expected_text', 'ops'} & payload.keys()
    cleared = save(client, candidate_headers, artifact, [{'kind': 'set_font', 'id': 's1-title', 'family': None}])
    assert cleared.status_code == 201, cleared.text
    title = parse_deck(cleared.json()['artifact']['latest_revision']['content']).xpath('//*[@data-id="s1-title"]')[0]
    assert title.get('style') == 'font-size:var(--deck-size-lg)'


@pytest.mark.parametrize(('op', 'rule', 'element_id'), [
    ({'kind': 'set_text', 'id': 's1-title', 'html': 'Edit', 'expected_text': 'stale'}, 'expected_text', 's1-title'),
    ({'kind': 'set_text', 'id': 's1-title', 'html': 'é' * 16384, 'expected_text': ''}, 'file_size', None),
])
def test_deck_transaction_refusal_is_atomic_and_names_rule(client, candidate_headers, saved_deck, op, rule, element_id):
    response = save(client, candidate_headers, saved_deck, [op])
    assert response.status_code == 409, response.text
    assert response.json()['error_code'] == 'deck_html_invalid'
    assert response.json()['rule'] == rule
    assert response.json()['element_id'] == element_id
    assert response.json()['op_kind'] == (None if rule == 'file_size' else op['kind'])
    assert response.json()['error_detail'] == f'deck_html_invalid:{rule}'
    assert response.json()['request_id'] == response.headers['x-request-id']
    assert workspace_service.get_artifact(saved_deck['artifact_id'])['latest_revision_id'] == saved_deck['latest_revision_id']
    assert not any(e['event_type'] == 'artifact_revision_saved'
                   for e in session_repository.list_events(saved_deck['session_id']))


def test_deck_transaction_stale_base_returns_current_revision(client, candidate_headers, saved_deck):
    ops = [{'kind': 'set_text', 'id': 's1-title', 'html': 'Plan', 'expected_text': ''}]
    first = save(client, candidate_headers, saved_deck, ops)
    assert first.status_code == 201, first.text
    stale = save(client, candidate_headers, saved_deck, ops)
    assert stale.status_code == 409, stale.text
    assert stale.json()['error_code'] == 'stale_base_revision'
    assert stale.json()['error_detail'] == 'stale_base_revision'
    assert stale.json()['request_id'] == stale.headers['x-request-id']
    current = stale.json()['current_revision']
    saved = first.json()['artifact']['latest_revision']
    assert current['revision_id'] == saved['revision_id']
    assert current['content'] == saved['content']
    assert current['content_hash'] == saved['content_hash']
    conflict = next(e for e in session_repository.list_events(saved_deck['session_id'])
                    if e['event_type'] == 'artifact_save_conflicted')
    assert str(UUID(conflict['payload']['attempted_base_revision_id'])) == saved_deck['latest_revision_id']


def test_deck_transaction_replays_client_save_id(client, candidate_headers, saved_deck):
    ops = [{'kind': 'set_text', 'id': 's1-title', 'html': 'Plan', 'expected_text': ''}]
    client_save_id = str(uuid4())
    first = save(client, candidate_headers, saved_deck, ops, client_save_id=client_save_id)
    assert first.status_code == 201, first.text
    later = save(client, candidate_headers, first.json()['artifact'], [
        {'kind': 'set_text', 'id': 's1-title', 'html': 'Later', 'expected_text': 'Plan'},
    ])
    assert later.status_code == 201, later.text
    replay = save(client, candidate_headers, saved_deck, ops, client_save_id=client_save_id)
    assert replay.status_code == 201, replay.text
    assert replay.json() == first.json()
    assert workspace_service.get_artifact(saved_deck['artifact_id'])['latest_revision_id'] == later.json()['artifact']['latest_revision_id']
    events = session_repository.list_events(saved_deck['session_id'])
    assert sum(e['event_type'] == 'artifact_revision_saved' for e in events) == 2
    assert not any(e['event_type'] == 'artifact_save_conflicted' for e in events)
    changed = save(client, candidate_headers, saved_deck, [
        {**ops[0], 'html': 'Different'},
    ], client_save_id=client_save_id)
    assert changed.status_code == 409, changed.text
    assert changed.json()['detail'] == 'client_save_id_conflict'


def test_deck_transaction_no_op_is_refused(client, candidate_headers, saved_deck):
    response = save(client, candidate_headers, saved_deck, [
        {'kind': 'set_text', 'id': 's1-title', 'html': '', 'expected_text': ''},
    ])
    assert response.status_code == 409, response.text
    assert response.json()['detail'] == 'artifact_content_unchanged'


@pytest.mark.parametrize('extra', [
    {'ops': [{'kind': 'set_font', 'id': 's1-title', 'weight': None}] * 201},
    {'ops': []},
    {'unknown': True},
    {'base_revision_id': 'not-a-uuid'},
    {'ops': [{'kind': 'delete_element', 'id': 'Bad ID'}]},
])
def test_deck_transaction_request_bounds(client, candidate_headers, saved_deck, extra):
    extra = dict(extra)
    ops = extra.pop('ops', [{'kind': 'delete_element', 'id': 's1-sub'}])
    response = save(client, candidate_headers, saved_deck, ops, **extra)
    assert response.status_code == 422, response.text


def test_deck_transaction_rejects_other_tenant(client, saved_deck):
    from app.core.security import issue_access_token
    from app.services.org_directory import ensure_organization
    ensure_organization('tenant_b')
    token = issue_access_token(role='candidate', user_id='candidate_1', tenant_id='tenant_b').access_token
    response = save(client, {'Authorization': f'Bearer {token}'}, saved_deck, [
        {'kind': 'set_text', 'id': 's1-title', 'html': 'Other tenant', 'expected_text': ''},
    ])
    assert response.status_code == 404, response.text
    assert workspace_service.get_artifact(saved_deck['artifact_id'])['latest_revision_id'] == saved_deck['latest_revision_id']


@pytest.mark.parametrize('op', [
    {'kind': 'set_text', 'id': 's1-title', 'html': 'Plan', 'expected_text': '', 'extra': True},
    {'kind': 'set_font', 'id': 's1-title'},
    {'kind': 'set_font', 'id': 's1-title', 'size': '28px'},
    {'kind': 'insert_sibling', 'after_id': 's2-b1', 'new_id': 's2-b2', 'html': 'Next', 'extra': True},
    {'kind': 'delete_element', 'id': 's2-b2', 'extra': True},
    {'kind': 'unknown', 'id': 's1-title'},
])
def test_deck_operation_contract_refuses_invalid_fields(op):
    from app.schemas.workspace import DeckOperation
    with pytest.raises(ValidationError):
        TypeAdapter(DeckOperation).validate_python(op)
