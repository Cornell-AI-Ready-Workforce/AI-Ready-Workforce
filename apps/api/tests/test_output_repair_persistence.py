"""PostgreSQL gate: repaired HTML and its exact counts are stored atomically."""

from uuid import uuid4

import pytest

from app.content.formats.output_html_v1 import shared_parses
from app.content.candidate_workspace_identity import tool_result_sha256
from app.core.output_html import parse_output, canonicalize_output
from app.repositories.store import store
from app.services.ai_assistant_tools import ai_assistant_host
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_tool_invocations import complete_changeset_tool_invocation, invocation_exchange
from html_format_helpers import output_session
from output_html_helpers import doc
from workspace_helpers import seed_requested_tool_invocation


@pytest.mark.parametrize('existing', [False, True])
@pytest.mark.parametrize('fault', ['clean', 'mechanical', 'nested-list'])
def test_repaired_write_receipt_and_revision_survive_replay(client, existing, fault):
    session_id = output_session(seed=existing)
    invocation_id = str(uuid4())
    content = doc({
        'clean': '<p data-id="p">Value</p>',
        'mechanical': '<section data-id="stray"><p><code>Value</code></p></section>',
        'nested-list': '<ul><li data-id="a">Alpha<ul><li data-id="b">B</li></ul>Beta</li></ul>',
    }[fault])
    entry = {'path': 'outputs/plan.html', 'content': content}
    if existing:
        entry['base_revision_id'] = next(row['latest_revision_id'] for row in workspace_service.list_artifacts(session_id)
                                         if row['latest_revision']['metadata'].get('path') == entry['path'])
    arguments = {'summary': 'Edit', 'rationale': 'Requested', 'files': [entry]}
    invocation = seed_requested_tool_invocation(invocation_id=invocation_id, tenant_id='tenant_a', session_id=session_id,
        assistant_turn_id=str(uuid4()), request_message_id=str(uuid4()), step_index=0,
        provider_tool_call_id='write-repair', tool_name='write', arguments=arguments)
    with shared_parses():
        compiled = ai_assistant_host.compile_changeset_tool_call(session_id=session_id, tool_name='write',
                                                                 arguments=arguments)
        completed = complete_changeset_tool_invocation(invocation, compiled, 1)
    stored = store.candidate_workspace_tool_invocations[invocation_id]
    assert completed['result'] == stored['result'] == invocation_exchange(stored).output
    if fault == 'nested-list':
        assert stored['result']['repairs'] == [{'rule': 'content_model', 'count': 1}]
    elif fault == 'mechanical':
        assert stored['result']['repairs'] == [
            {'rule': 'forbidden_element', 'count': 1}, {'rule': 'structural_id', 'count': 1},
            {'rule': 'missing_id', 'count': 1},
        ]
    else:
        assert 'repairs' not in stored['result']
        payload = {'summary': compiled.summary, 'rationale': compiled.rationale,
                   'operations': list(compiled.operations), 'supersede_pending': compiled.supersede_pending}
        assert stored['result'] == {'changeset_id': completed['result']['changeset_id'], 'status': 'applied',
            'summary': compiled.summary, 'operation_count': 1, 'supersedes_changeset_id': None,
            'instruction_length': 1, 'compiled_sha256': tool_result_sha256(payload)}
    artifact = next(row for row in workspace_service.list_artifacts(session_id)
                    if row['latest_revision']['metadata'].get('path') == 'outputs/plan.html')
    body = artifact['latest_revision']['content']
    assert '<code' not in body
    root = parse_output(body)
    if fault == 'nested-list':
        assert [(item.get('data-id'), item.text) for item in root.findall('body/main/ul/li')] == [
            ('a', 'Alpha Beta'), ('b', 'B'),
        ]
    else:
        assert root.find('.//p').get('data-id')
    assert canonicalize_output(body).decode() == body
    assert complete_changeset_tool_invocation(invocation, compiled, 1) == completed
