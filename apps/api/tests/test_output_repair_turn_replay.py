"""PostgreSQL gates for real HTTP turn replay and output_transaction_v1 saves."""

import json

from app.core.config import get_settings
from app.providers.registry import invalidate_tenant_provider_cache
from app.repositories.store import store
from app.services.candidate_workspace import workspace_service
from html_format_helpers import output_session
from helpers import create_frozen_session
from output_html_helpers import doc


def test_repaired_write_turn_returns_its_stored_changeset_on_the_same_message(client, candidate_headers, monkeypatch):
    session_id = output_session(seed=False)
    sent = client.post(f'/v1/sessions/{session_id}/workspace/messages', headers=candidate_headers,
                       json={'body': 'Draft the plan.', 'metadata': {}})
    assert sent.status_code == 201, sent.text
    calls = []
    def completion(**kwargs):
        calls.append(kwargs)
        return {'choices': [{'message': {'content': None, 'tool_calls': [{
            'id': 'repair-write', 'type': 'function', 'function': {'name': 'write', 'arguments': json.dumps({
                'summary': 'Draft', 'rationale': 'Requested', 'files': [{'path': 'outputs/plan.html',
                    'content': doc('<p>Value <code>x</code></p>')}]})}}]}}]}
    monkeypatch.setattr('app.providers.litellm_provider._default_completion_fn', completion)
    monkeypatch.setattr(get_settings(), 'model_assistant', 'gemini/gemini-3.7-flash')
    invalidate_tenant_provider_cache('tenant_a')
    url = f'/v1/sessions/{session_id}/workspace/assistant/turn'
    request = {'request_message_id': sent.json()['message_id']}
    first = client.post(url, headers=candidate_headers, json=request)
    assert first.status_code == 201, first.text
    assert first.json()['kind'] == 'change_set'
    receipt = store.candidate_workspace_tool_invocations.values_where(session_id=session_id, tool_name='write')[0]
    assert receipt['result']['repairs'] == [
        {'rule': 'forbidden_element', 'count': 1}, {'rule': 'missing_id', 'count': 1}]
    changeset = workspace_service.get_changeset(first.json()['changeset']['changeset_id'])
    replay = client.post(url, headers=candidate_headers, json=request)
    assert replay.status_code == 201, replay.text
    assert replay.json() == first.json()
    assert replay.json()['changeset']['changeset_id'] == changeset['changeset_id']
    assert len(calls) == 1


def test_real_candidate_transaction_refuses_stray_id_without_repairing(client, candidate_headers):
    session_id = str(create_frozen_session(status='active', policy={
        'raw_content_opt_in': False, 'assistant_mode': 'assessment_ai_assisted',
        'direct_edit_capability_version': '1.0'}).id)
    artifact = workspace_service.create_artifact(session_id=session_id, artifact_type='html', title='plan.html',
        content=doc('<p data-id="p">Before</p>'), created_by_actor='system',
        metadata={'content_mode': 'output_html_v1', 'path': 'outputs/plan.html'})
    response = client.post(
        f'/v1/sessions/{session_id}/workspace/artifacts/{artifact["artifact_id"]}/revisions',
        headers=candidate_headers, json={'schema_version': 'output_transaction_v1',
            'base_revision_id': artifact['latest_revision_id'],
            'ops': [{'kind': 'set_text', 'id': 'p', 'expected_text': 'Before',
                     'html': '<span data-id="x">Value</span>'}]})
    assert response.status_code == 409, response.text
    assert response.json()['rule'] == 'structural_id'
    assert workspace_service.get_artifact(artifact['artifact_id'])['latest_revision_id'] == artifact['latest_revision_id']
