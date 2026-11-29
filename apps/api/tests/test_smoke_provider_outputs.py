"""Smoke-provider edits and creation of output_html_v1 files: chips, long files and paged reads."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from app.providers.contracts import AssistantToolExchange, AssistantTurnToolCallProviderOutput
from app.providers.smoke_provider import SmokeProvider
from app.services.candidate_workspace import workspace_service
from app.core.config import get_settings
from app.providers.registry import invalidate_tenant_provider_cache
from app.services.candidate_workspace_turn.prompt import _render_prompt as _render_assistant_turn_prompt


# Duplicated from test_smoke_provider_changesets on purpose: a module fixture is not shared, and the
# baselined conftest may not grow.
@pytest.fixture()
def smoke_provider_for_tenant(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(get_settings(), "model_provider", "smoke")
    invalidate_tenant_provider_cache("tenant_a")
    yield
    invalidate_tenant_provider_cache("tenant_a")


@pytest.mark.parametrize('chip', [None, 'subject'])
def test_output_smoke_turn_edits_one_element(client, candidate_headers, smoke_provider_for_tenant, chip):
    from app.core.output_html import parse_output
    from app.core.output_html_text import extract_output_text
    from html_format_helpers import EMAIL, output_session
    from test_candidate_workspace_html_context import _element_segment, _item

    session_id = output_session({'update': 'email'}, contents={'update': EMAIL})
    email = next(artifact for artifact in workspace_service.list_artifacts(session_id)
                 if artifact['latest_revision']['metadata'].get('path') == 'outputs/update.html')
    metadata = {}
    if chip:
        selection = _item(email, [_element_segment(chip, 'Q3 West')])
        added = client.post(f'/v1/sessions/{session_id}/workspace/context', headers=candidate_headers, json=selection)
        assert added.status_code == 201, added.text
        metadata['context_item_ids'] = [selection['context_item_id']]
    sent = client.post(f'/v1/sessions/{session_id}/workspace/messages', headers=candidate_headers,
                       json={'body': 'Revise update.html.', 'metadata': metadata})
    assert sent.status_code == 201, sent.text
    turn = client.post(f'/v1/sessions/{session_id}/workspace/assistant/turn', headers=candidate_headers,
                       json={'request_message_id': sent.json()['message_id']})
    assert turn.status_code == 201, turn.text
    assert turn.json()['changeset']['status'] == 'applied'

    def texts(content):
        projection = extract_output_text(parse_output(content))
        return {**{field['id']: field['text'] for field in projection['fields']},
                **{node['id']: node['text'] for node in projection['body']}}

    before = texts(email['latest_revision']['content'])
    after = texts(workspace_service.get_artifact(email['artifact_id'])['latest_revision']['content'])
    # Without a chip the edit lands in the body, never in a header field.
    target = chip or 'p1'
    assert after == {**before, target: before[target] + ' Smoke-provider draft update.'}


def _smoke_output_turn(client, candidate_headers, session_id, body, chip=None):
    from test_candidate_workspace_html_context import _element_segment, _item

    metadata = {}
    if chip is not None:
        artifact, element_id, quote = chip
        selection = _item(artifact, [_element_segment(element_id, quote)])
        added = client.post(f'/v1/sessions/{session_id}/workspace/context', headers=candidate_headers, json=selection)
        assert added.status_code == 201, added.text
        metadata['context_item_ids'] = [selection['context_item_id']]
    sent = client.post(f'/v1/sessions/{session_id}/workspace/messages', headers=candidate_headers,
                       json={'body': body, 'metadata': metadata})
    assert sent.status_code == 201, sent.text
    turn = client.post(f'/v1/sessions/{session_id}/workspace/assistant/turn', headers=candidate_headers,
                       json={'request_message_id': sent.json()['message_id']})
    assert turn.status_code == 201, turn.text
    return turn.json()


@pytest.mark.parametrize('same_title', [False, True])
def test_output_smoke_chip_edits_the_file_it_names_and_refuses_an_ambiguous_one(
    client, candidate_headers, smoke_provider_for_tenant, same_title,
):
    from html_format_helpers import DOCUMENT, EMAIL, output_session

    titled = (lambda body: body.replace('<title></title>', '<title>Q3</title>')) if same_title else (lambda body: body)
    session_id = output_session({'plan': 'document', 'update': 'email'},
                                contents={'plan': titled(DOCUMENT), 'update': titled(EMAIL)})
    files = {artifact['latest_revision']['metadata']['path']: artifact for artifact in workspace_service.list_artifacts(session_id)}
    update = files['outputs/update.html']
    turn = _smoke_output_turn(client, candidate_headers, session_id, 'Revise this.', (update, 'p1', 'Numbers attached.'))
    after = {path: workspace_service.get_artifact(artifact['artifact_id'])['latest_revision']['content']
             for path, artifact in files.items()}
    assert after['outputs/plan.html'] == files['outputs/plan.html']['latest_revision']['content']
    if same_title:
        # Both files hold p1 under the label "Q3": the smoke provider edits neither.
        assert turn['kind'] != 'change_set' and after['outputs/update.html'] == update['latest_revision']['content']
        return
    assert turn['changeset']['status'] == 'applied'
    assert '<p data-id="p1">Numbers attached. Smoke-provider draft update.</p>' in after['outputs/update.html']


@pytest.mark.parametrize('chip', [False, True])
def test_output_smoke_edits_a_near_1_mb_file_from_its_first_part(client, candidate_headers, smoke_provider_for_tenant, chip):
    from app.core.output_html import canonicalize_output
    from html_format_helpers import DOCUMENT, output_session

    paragraphs = ''.join(f'\n  <p data-id="p{number}">Paragraph {number} of the long plan.</p>' for number in range(2, 16_500))
    body = canonicalize_output(DOCUMENT.replace('\n</main>', paragraphs + '\n</main>')).decode()
    assert 960_000 < len(body.encode()) < 1_048_576
    session_id = output_session({'plan': 'document'}, contents={'plan': body})
    plan = next(artifact for artifact in workspace_service.list_artifacts(session_id)
                if artifact['latest_revision']['metadata'].get('path') == 'outputs/plan.html')
    deep = 'Paragraph 16000 of the long plan.'
    turn = _smoke_output_turn(client, candidate_headers, session_id, 'Revise plan.html.',
                              (plan, 'p16000', deep) if chip else None)
    assert turn['changeset']['status'] == 'applied'
    old = deep if chip else 'Revenue grew <strong>4%</strong>.'
    saved = workspace_service.get_artifact(plan['artifact_id'])['latest_revision']['content']
    assert saved == body.replace(old, old + ' Smoke-provider draft update.')
    # One read of the first part and the patch: far inside the 24-step turn budget.
    tools = [event['payload'].get('tool') for event in session_repository_events(session_id)
             if event['event_type'] == 'assistant_context_read']
    assert tools.count('read') == 1


def test_smoke_read_window_keeps_only_the_latest_start_and_its_revision():
    from app.providers.smoke_reads import read_window

    def part(revision, offset, text, total, last=False):
        output = {'artifact_id': 'a1', 'path': 'outputs/plan.html', 'revision_id': revision, 'content': text,
                  **({'content_offset': offset} if offset else {})}
        if not last:
            output.update(content=text + '\n[Content truncated]', truncated=True,
                          truncation={'content_bytes_returned': len(text.encode()), 'content_bytes_total': total})
        arguments = {'artifact_id': 'a1', **({'offset': offset} if offset else {})}
        return AssistantToolExchange(tool_call_id=f'{revision}-{offset}', tool_name='read', arguments=arguments,
                                     output=output)

    target = {'artifact_id': 'a1', 'path': 'outputs/plan.html'}
    history = (part('r1', 0, 'aaaa', 12), part('r1', 4, 'bbbb', 12),  # two parts of revision 1
               part('r2', 0, 'AAAA', 12), part('r1', 8, 'cccc', 12, last=True))  # revision 2 restarts; a stale part
    window, offset = read_window(target, history)
    assert (window['content'], window['window'], window['revision_id'], offset) == ('AAAA', True, 'r2', 4)
    window, offset = read_window(target, (*history, part('r2', 4, 'BBBB', 12), part('r2', 8, 'CCCC', 12, last=True)))
    assert (window['content'], 'window' in window, offset) == ('AAAABBBBCCCC', False, None)


def session_repository_events(session_id):
    from app.repositories.runtime import session_repository

    return session_repository.list_events(session_id)


def test_smoke_creates_an_output_file_at_a_slot_path(client):
    from html_format_helpers import canonical_template, output_session
    from test_candidate_workspace_change_compilers import _compile_tool
    from workspace_helpers import complete_workspace_changeset
    from app.services.candidate_workspace_turn.prompt import _visible_workspace_manifest
    from app.services.candidate_workspace_tool_registry import tool_definitions_for_model

    session_id = output_session({'update': 'email'}, seed=False)
    manifest = _visible_workspace_manifest({
        'session': {'session_id': session_id}, 'artifacts': workspace_service.list_artifacts(session_id),
    }, frozenset())
    prompt = _render_assistant_turn_prompt(
        governed_prompt='Candidate message:\nCreate outputs/update.html.', visible_workspace=manifest,
        shell_available=False,
    )
    call = SmokeProvider(agent_type='assistant').workspace_turn(prompt, tools=tool_definitions_for_model('gemini/gemini-3.7-flash'))
    assert isinstance(call, AssistantTurnToolCallProviderOutput) and call.tool_name == 'write'
    assert call.arguments['files'] == [{'path': 'outputs/update.html', 'content': ''}]
    complete_workspace_changeset(**_compile_tool(session_id=session_id, tool_name='write', arguments=call.arguments))
    created = workspace_service.list_artifacts(session_id)[0]['latest_revision']
    assert (created['metadata']['content_mode'], created['content']) == ('output_html_v1', canonical_template('email'))


def test_the_smoke_model_creates_an_output_file_with_write_in_the_stack(client, candidate_headers, smoke_provider_for_tenant):
    from html_format_helpers import canonical_template, output_session

    session_id = output_session({'update': 'email'})
    turn = _smoke_output_turn(client, candidate_headers, session_id, 'Create outputs/notes.html.')
    assert turn['changeset']['status'] == 'applied'
    created = next(artifact for artifact in workspace_service.list_artifacts(session_id)
                   if artifact['latest_revision']['metadata'].get('path') == 'outputs/notes.html')['latest_revision']
    # H30: a new .html file at a path no slot names starts from the document template.
    assert (created['format'], created['content']) == ('output_html_v1', canonical_template('document'))


def test_a_smoke_edit_the_contract_refuses_ends_with_the_refusal_message(client, candidate_headers, smoke_provider_for_tenant):
    from html_format_helpers import filled, output_session
    from app.repositories.runtime import session_repository

    deck = filled('deck', {'s5-title': 'Revenue', 's5-r1c1': 'West', 's5-r1c2': '1.2'})
    session_id = output_session({'brief': 'deck'}, contents={'brief': deck})
    brief = next(artifact for artifact in workspace_service.list_artifacts(session_id)
                 if artifact['latest_revision']['metadata'].get('path') == 'outputs/brief.html')
    turn = _smoke_output_turn(client, candidate_headers, session_id, 'Revise this.', (brief, 's5-r1c2', '1.2'))
    assert turn['message']['body'] == 'A chart cell holds a number, such as 1.2 or $1,250. Edit the cell and try again.'
    assert workspace_service.get_artifact(brief['artifact_id'])['latest_revision_id'] == brief['latest_revision_id']
    failed = [event for event in session_repository.list_events(session_id)
              if event['event_type'] == 'assistant_changeset_prepare_failed']
    assert [event['payload']['error_code'] for event in failed] == ['output_contract_violation']
