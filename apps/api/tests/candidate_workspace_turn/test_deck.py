import json
from uuid import UUID

import pytest

from app.core.config import get_settings
from app.providers.registry import invalidate_tenant_provider_cache
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_turn.prompt import (
    _render_prompt,
)
from app.repositories.runtime import session_repository
from workspace_turn_helpers import (
    _post_message,
    _session,
)


def test_legacy_deck_prompt_includes_the_deliverable_contract(client, admin_headers, monkeypatch):
    import yaml
    from deck_helpers import create_deck_smoke_session
    from app.services.assistant import POLICY_PATH
    from app.services.candidate_workspace_turn.prompt import _visible_workspace_manifest

    session_id = create_deck_smoke_session(client, admin_headers)
    session = session_repository.get_session(session_id)
    snapshot = {**session.instrument_snapshot, 'assistant_persona': 'legacy'}
    monkeypatch.setattr(session_repository, 'get_session', lambda _: session.model_copy(update={'instrument_snapshot': snapshot}))
    artifacts = workspace_service.list_artifacts(session_id)
    manifest = _visible_workspace_manifest({'session': {'session_id': session_id}, 'artifacts': artifacts}, frozenset())
    assert 'active_changeset' in manifest
    expected_contract = yaml.safe_load(POLICY_PATH.read_text())['deck_contract']
    prompt = _render_prompt(
        governed_prompt='Candidate message:\nRevise the deliverable.', visible_workspace=manifest,
        shell_available=False, candidate_request='Revise the deliverable.', assistant_persona='legacy',
        workspace_context='Shared workspace', conversation='',
    )
    assert prompt.count(expected_contract) == 1
    assert '"slide_count": 6' in prompt


def test_deck_slide_count_does_not_validate_stored_content(client, admin_headers, monkeypatch):
    from deck_helpers import create_deck_smoke_session
    from app.core import deck_html
    from app.services.candidate_workspace_turn.prompt import _visible_workspace_manifest

    session_id = create_deck_smoke_session(client, admin_headers)
    artifacts = workspace_service.list_artifacts(session_id)
    deck = next(row for row in artifacts if row['latest_revision']['metadata'].get('content_mode') == 'deck_html_v1')
    deck['latest_revision']['content'] = deck['latest_revision']['content'].replace(
        '</main>', '<!-- <section data-slide="7">example</section> --><script>old()</script></main>',
    )
    monkeypatch.setattr(deck_html, 'parse_deck', lambda *_: pytest.fail('prompt assembly validated a stored deck'))
    manifest = _visible_workspace_manifest({'session': {'session_id': session_id}, 'artifacts': artifacts}, frozenset())
    assert next(slot for slot in manifest['deliverable_slots'] if slot['slot_id'] == 'workforce_plan')['slide_count'] == 6
    deck['latest_revision']['content'] = None
    manifest = _visible_workspace_manifest({'session': {'session_id': session_id}, 'artifacts': artifacts}, frozenset())
    assert next(slot for slot in manifest['deliverable_slots'] if slot['slot_id'] == 'workforce_plan')['slide_count'] == 0


def test_deck_contract_error_retries_and_stores_canonical(client, candidate_headers, monkeypatch):
    old, invalid, rule, element_id = ' data-id="s1-title"', '', 'missing_id', None
    from pathlib import Path
    from app.content.deck_html_rules import DeckHTMLValidationError
    from app.core.deck_html import canonicalize_deck
    source = (Path(__file__).parents[2] / "fixtures/deck_v1/sample.html").read_text()
    with pytest.raises(DeckHTMLValidationError) as validator_error:
        canonicalize_deck(source.replace(old, invalid))
    assert validator_error.value.rule == rule
    assert validator_error.value.element_id == element_id
    session_id = _session()
    artifact = workspace_service.create_artifact(
        session_id=session_id, artifact_type='html', title='Deck', content=source,
        created_by_actor='system', metadata={'path': 'deck.html', 'content_mode': 'deck_html_v1'},
    )
    message_id = _post_message(client, candidate_headers, session_id, 'Revise the deck title.')
    calls = []
    corrected = source.replace('Q3 workforce plan', 'Q4 workforce plan').replace('data-id="s1"', "data-id='s1'")

    def completion(**kwargs):
        calls.append(kwargs)
        hunks = ([{'old_text': old, 'new_text': invalid}] if len(calls) == 1
                 else [{'old_text': source, 'new_text': corrected}])
        return {'choices': [{'message': {'content': None, 'tool_calls': [{
            'id': f'deck-{len(calls)}', 'type': 'function', 'function': {
                'name': 'patch', 'arguments': json.dumps({
                    'summary': 'Revise deck', 'rationale': 'Requested edit',
                    'files': [{'path': 'deck.html', 'base_revision_id': artifact['latest_revision_id'], 'hunks': hunks}],
                }),
            },
        }]}}]}

    monkeypatch.setattr('app.providers.litellm_provider._default_completion_fn', completion)
    invalidate_tenant_provider_cache('tenant_a')
    response = client.post(f'/v1/sessions/{session_id}/workspace/assistant/turn',
                           headers=candidate_headers, json={'request_message_id': message_id})
    assert response.status_code == 201, response.text
    assert response.json()['changeset']['status'] == 'applied'
    assert len(calls) == 2
    error = json.loads(calls[1]['messages'][-1]['content'])
    assert error['error_code'] == 'deck_contract_violation'
    assert error['message'] == (
        f'Correct the patch call for deck_contract_violation. {validator_error.value.rule}; '
        f'element_id={validator_error.value.element_id} Then retry the patch call.'
    )
    assert workspace_service.get_artifact(artifact['artifact_id'])['latest_revision']['content'] == canonicalize_deck(corrected).decode()


@pytest.mark.parametrize('edit', ['inside', 'sibling', 'invalid', 'character_cap'])
def test_deck_write_enforces_selection_and_reports_refusal(client, candidate_headers, monkeypatch, edit):
    from test_candidate_workspace_context import _deck_artifact, _deck_selection

    session_id = _session()
    artifact = _deck_artifact(session_id)
    source = artifact['latest_revision']['content']
    selection = _deck_selection(artifact)
    added = client.post(f'/v1/sessions/{session_id}/workspace/context', headers=candidate_headers, json=selection)
    assert added.status_code == 201, added.text
    sent = client.post(f'/v1/sessions/{session_id}/workspace/messages', headers=candidate_headers,
                       json={'body': 'Revise this element.', 'metadata': {'context_item_ids': [selection['context_item_id']]}})
    assert sent.status_code == 201, sent.text
    if edit == 'inside':
        changed = source.replace('Net change: <strong>+21</strong>', 'Net growth: <strong>+21</strong>')
    elif edit == 'sibling':
        changed = source.replace('<h1 data-id="s1-title">', '<h1 data-id="s1-title">Unrequested ')
    elif edit == 'character_cap':
        changed = source.replace('<li data-id="s3-b1">', '<li data-id="s3-b1">' + 'x' * 200001)
    else:
        changed = source.replace('<li data-id="s3-b1">', '<li data-id="s3-b1" style="font-size:12px">')
    calls = []

    def completion(**kwargs):
        calls.append(kwargs)
        if len(calls) > 1:
            return {'choices': [{'message': {'content': 'Done.'}}]}
        return {'choices': [{'message': {'content': None, 'tool_calls': [{
            'id': 'deck-write', 'type': 'function', 'function': {
                'name': 'write', 'arguments': json.dumps({
                    'summary': 'Revise deck', 'rationale': 'Requested edit',
                    'files': [{'path': 'outputs/workforce_plan.html', 'base_revision_id': artifact['latest_revision_id'],
                               'content': changed}],
                }),
            },
        }]}}]}

    monkeypatch.setattr('app.providers.litellm_provider._default_completion_fn', completion)
    monkeypatch.setattr(get_settings(), 'model_assistant', 'gemini/gemini-3.7-flash')
    invalidate_tenant_provider_cache('tenant_a')
    response = client.post(f'/v1/sessions/{session_id}/workspace/assistant/turn', headers=candidate_headers,
                           json={'request_message_id': sent.json()['message_id']})
    assert response.status_code == 201, response.text
    saved = workspace_service.get_artifact(artifact['artifact_id'])['latest_revision']
    if edit == 'inside':
        assert response.json()['changeset']['status'] == 'applied'
        assert saved['content'] == changed
    else:
        assert saved['revision_id'] == artifact['latest_revision_id']
        assert saved['content'] == source
        expected = {
            'invalid': 'This change sets a font the deck’s controls don’t offer. Use the font controls.',
            'sibling': 'The assistant’s change edits text outside the part you selected. Ask again about that part only.',
            'character_cap': 'The deck is larger than the allowed size of 32 KB. Shorten the text.',
        }[edit]
        assert response.json()['message']['body'] == expected
        assert 'Done.' not in response.text
        assert not any(event['event_type'] == 'changeset_created'
                       for event in session_repository.list_events(UUID(session_id)))
