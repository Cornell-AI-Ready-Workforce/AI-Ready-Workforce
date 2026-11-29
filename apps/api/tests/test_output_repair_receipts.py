"""Repair counts stay in receipts and out of the change-set fingerprint."""

import pytest

from app.content.candidate_workspace_identity import tool_result_sha256
from app.services.candidate_workspace_tool_invocations import complete_changeset_tool_invocation
from app.repositories.store import store
from output_html_helpers import doc
from output_repair_helpers import compiler_workspace, compile_write


@pytest.mark.parametrize('faulty', [False, True])
def test_repair_counts_are_forwarded_to_the_atomic_tool_receipt(monkeypatch, faulty):
    body = doc('<p>Value <code>x</code></p>' if faulty else '<p data-id="p">Value</p>')
    with compiler_workspace(monkeypatch):
        compiled = compile_write(body)
    calls = []
    monkeypatch.setattr(store, 'complete_candidate_workspace_changeset_tool_invocation',
                        lambda **kwargs: calls.append(kwargs) or kwargs)
    result = complete_changeset_tool_invocation({'invocation_id': 'invocation', 'tool_name': 'write'}, compiled, 1)
    payload = {'summary': compiled.summary, 'rationale': compiled.rationale, 'operations': list(compiled.operations),
               'supersede_pending': compiled.supersede_pending}
    if faulty:
        expected = [{'rule': 'forbidden_element', 'count': 1}, {'rule': 'missing_id', 'count': 1}]
        assert result['repairs'] == expected
    else:
        assert 'repairs' not in result
    assert calls[0]['compiled_sha256'] == tool_result_sha256(payload)


def test_repaired_receipt_passes_the_real_linked_changeset_replay_check(monkeypatch):
    from app.services.candidate_workspace_turn.replay_validation import _prepare_chain_validators

    with compiler_workspace(monkeypatch):
        compiled = compile_write(doc('<p>Value <code>x</code></p>'))
    captured = {}
    def complete(**kwargs):
        captured.update(kwargs)
        return {'result': {'compiled_sha256': kwargs['compiled_sha256'], 'repairs': kwargs['repairs']}}
    monkeypatch.setattr(store, 'complete_candidate_workspace_changeset_tool_invocation', complete)
    row = complete_changeset_tool_invocation({'invocation_id': 'invocation', 'tool_name': 'write'}, compiled, 1)
    changeset = {key: captured[key] for key in ('summary', 'rationale', 'operations')}
    changeset.update(tenant_id='tenant', session_id='session', created_by_actor='assistant')
    from app.services.candidate_workspace import workspace_service

    monkeypatch.setattr(workspace_service, 'get_changeset', lambda _: changeset)
    _, _, require_linked_changeset = _prepare_chain_validators(
        completed_events=[], failed_events=[], invocation_rows=[], position=lambda _: 0,
        request_message_id='message', requested_events=[], session_id='session', started={},
        tenant_id='tenant', turn_id='turn')
    assert require_linked_changeset('changeset', {'arguments': {}, 'result': row['result']}) is changeset
    assert row['result']['repairs'] == list(compiled.repairs)
