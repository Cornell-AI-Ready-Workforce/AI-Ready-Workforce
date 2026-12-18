from __future__ import annotations

from collections.abc import Iterator

import pytest

from helpers import create_candidate_workspace_family
from app.core.config import get_settings
from app.providers.contracts import (
    AssistantToolExchange,
    AssistantTurnTextProviderOutput,
    AssistantTurnToolCallProviderOutput,
)
from app.providers.registry import invalidate_tenant_provider_cache
from app.providers.smoke_provider import SmokeProvider
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_turn.prompt import (
    _render_prompt as _render_assistant_turn_prompt,
)
from app.services.candidate_workspace_tool_registry import (
    tool_definitions_for_provider,
)


@pytest.fixture()
def smoke_provider_for_tenant(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    settings = get_settings()
    monkeypatch.setattr(settings, "model_provider", "smoke")
    invalidate_tenant_provider_cache("tenant_a")
    yield
    invalidate_tenant_provider_cache("tenant_a")




@pytest.mark.parametrize('with_chip', [False, True])
def test_deck_smoke_turn_edits_one_element_and_advances_preview(
    client, admin_headers, candidate_headers, smoke_provider_for_tenant, with_chip,
):
    from deck_helpers import create_deck_smoke_session
    from test_candidate_workspace_context import _deck_selection
    from app.core.deck_html import extract_deck_text, parse_deck

    session_id = create_deck_smoke_session(client, admin_headers)
    deck = next(artifact for artifact in workspace_service.list_artifacts(session_id)
                if artifact['latest_revision']['metadata'].get('content_mode') == 'deck_html_v1')
    before = deck['latest_revision']
    prior = extract_deck_text(parse_deck(before['content']))
    elements = {element['id']: element['text'] for slide in prior['slides'] for element in slide['elements']}
    target_id = 's3-b1' if with_chip else prior['slides'][0]['elements'][0]['id']
    metadata = {}
    if with_chip:
        selection = _deck_selection(deck)
        added = client.post(f'/v1/sessions/{session_id}/workspace/context', headers=candidate_headers, json=selection)
        assert added.status_code == 201, added.text
        metadata['context_item_ids'] = [selection['context_item_id']]
    sent = client.post(f'/v1/sessions/{session_id}/workspace/messages', headers=candidate_headers,
                       json={'body': 'Revise workforce_plan.html.', 'metadata': metadata})
    assert sent.status_code == 201, sent.text
    turn = client.post(f'/v1/sessions/{session_id}/workspace/assistant/turn', headers=candidate_headers,
                       json={'request_message_id': sent.json()['message_id']})
    assert turn.status_code == 201, turn.text
    assert turn.json()['kind'] == 'change_set'
    assert turn.json()['changeset']['status'] == 'applied'
    after = workspace_service.get_artifact(deck['artifact_id'])['latest_revision']
    assert after['revision_id'] != before['revision_id']
    assert after['revision_number'] == before['revision_number'] + 1
    current = extract_deck_text(parse_deck(after['content']))
    actual = {element['id']: element['text'] for slide in current['slides'] for element in slide['elements']}
    assert actual == {**elements, target_id: elements[target_id] + ' Smoke-provider draft update.'}
    assert [slide['id'] for slide in current['slides']] == [slide['id'] for slide in prior['slides']]
    assert [slide['notes'] for slide in current['slides']] == [slide['notes'] for slide in prior['slides']]


def _deck_only_session(client, admin_headers):
    from pathlib import Path
    from app.repositories.runtime import source_pack_repository
    from family_unit import attach_unit

    family = create_candidate_workspace_family()
    pack = source_pack_repository.get_pack(family.flow_config.attempts[0].source_pack_id)
    deck = next(material for material in pack.materials if material.metadata.get('deliverable') == 'action_plan')
    deck.title = 'workforce_plan.html'
    deck.content = (Path(__file__).parents[1] / 'fixtures/deck_v1/template.html').read_text()
    deck.metadata.update(path='outputs/workforce_plan.html', artifact_type='html', content_mode='deck_html_v1')
    source_pack_repository.save_pack(pack)
    attach_unit(family.id, roles=False)
    session = client.post('/v1/sessions', headers=admin_headers, json={
        'task_family_id': str(family.id), 'candidate_id': 'candidate_1',
        'policy': {'workspace_runtime': 'candidate_workspace', 'raw_content_opt_in': True,
                   'assistant_mode': 'assessment_ai_assisted'},
    })
    assert session.status_code == 201, session.text
    return session.json()['id']


@pytest.mark.parametrize('deck_family', [False, True])
def test_smoke_creates_html_deck_from_deliverable_with_generic_write(client, admin_headers, deck_family):
    from test_candidate_workspace_change_compilers import _compile_tool, _session
    from workspace_helpers import complete_workspace_changeset
    from app.services.candidate_workspace_turn.prompt import _visible_workspace_manifest
    from app.services.candidate_workspace_tool_registry import tool_definitions_for_model

    session_id = _deck_only_session(client, admin_headers) if deck_family else _session()
    manifest = _visible_workspace_manifest({
        'session': {'session_id': session_id}, 'artifacts': workspace_service.list_artifacts(session_id),
    }, frozenset())
    prompt = _render_assistant_turn_prompt(
        governed_prompt='Candidate message:\nCreate outputs/new.html.', visible_workspace=manifest,
        shell_available=False,
    )
    provider = SmokeProvider(agent_type='assistant')
    tools = tool_definitions_for_model('gemini/gemini-3.7-flash')
    call = provider.workspace_turn(prompt, tools=tools)
    if not deck_family:
        assert isinstance(call, AssistantTurnTextProviderOutput)
        assert workspace_service.list_artifacts(session_id) == []
        return
    assert isinstance(call, AssistantTurnToolCallProviderOutput)
    assert call.tool_name == 'write'
    assert call.arguments['files'] == [{'path': 'outputs/new.html', 'content': ''}]
    compiled = _compile_tool(session_id=session_id, tool_name=call.tool_name, arguments=call.arguments)
    complete_workspace_changeset(**compiled)
    artifact = next(a for a in workspace_service.list_artifacts(session_id) if a['latest_revision']['metadata'].get('path') == 'outputs/new.html')
    assert artifact['artifact_type'] == 'html'
    assert artifact['latest_revision']['metadata']['content_mode'] == 'deck_html_v1'
    assert '<h1 data-id="s1-title"></h1>' in artifact['latest_revision']['content']
    after_write = provider.workspace_turn(prompt, tools=tools, tool_history=(AssistantToolExchange(
        tool_call_id=call.tool_call_id, tool_name=call.tool_name, arguments=call.arguments, output={},
    ),))
    assert isinstance(after_write, AssistantTurnTextProviderOutput)


def test_mixed_deck_smoke_new_html_write_uses_output_document(client, admin_headers):
    from deck_helpers import create_deck_smoke_session
    from test_candidate_workspace_change_compilers import _compile_tool
    from workspace_helpers import complete_workspace_changeset
    from app.content.output_slots import output_deliverable_profiles
    from app.core.output_html import parse_output
    from app.repositories.session_reads import get_current_instrument_snapshot
    from app.services.instrument_snapshot import deck_deliverable_keys

    session_id = create_deck_smoke_session(client, admin_headers)
    snapshot = get_current_instrument_snapshot(session_id)
    assert deck_deliverable_keys(snapshot) == {'workforce_plan'}
    assert output_deliverable_profiles(snapshot) == {'decision_email': 'email'}
    compiled = _compile_tool(session_id=session_id, tool_name='write', arguments={
        'summary': 'Create file', 'rationale': 'Requested',
        'files': [{'path': 'outputs/new.html', 'content': ''}],
    })
    complete_workspace_changeset(**compiled)
    artifact = next(a for a in workspace_service.list_artifacts(session_id)
                    if a['latest_revision']['metadata'].get('path') == 'outputs/new.html')
    assert artifact['artifact_type'] == 'html'
    assert artifact['latest_revision']['format'] == 'output_html_v1'
    assert artifact['latest_revision']['metadata']['content_mode'] == 'output_html_v1'
    assert parse_output(artifact['latest_revision']['content']).get('data-profile') == 'document'


@pytest.mark.parametrize("backend", ["disabled", "docker"])
@pytest.mark.parametrize("persona", [None, "generic_v3"])
def test_smoke_write_adds_a_note_only_when_required(persona, backend, monkeypatch):
    monkeypatch.setattr(get_settings(), "session_executor_backend", backend)
    provider = SmokeProvider(agent_type="assistant")
    tools = tool_definitions_for_provider(provider, assistant_persona=persona)
    request = "Create outputs/new.html."
    prompt = _render_assistant_turn_prompt(
        governed_prompt=f"Candidate message:\n{request}", candidate_request=request,
        assistant_persona=persona, workspace_context="", conversation="",
        shell_available=any(tool.name == "shell" for tool in tools),
        visible_workspace={"artifacts": [], "deliverable_slots": [{"content_mode": "deck_html_v1"}]},
    )
    call = provider.workspace_turn(prompt, tools=tools)
    assert call.tool_name == "write"
    assert ("supersede_pending" in call.arguments) == (persona is None or backend == "docker")
    if persona == "generic_v3":
        assert call.arguments["note"] == call.arguments["summary"]
    else:
        assert "note" not in call.arguments


@pytest.mark.parametrize("backend", ["disabled", "docker"])
def test_smoke_patch_matches_the_offered_arguments(backend, monkeypatch):
    monkeypatch.setattr(get_settings(), "session_executor_backend", backend)
    provider = SmokeProvider(agent_type="assistant")
    tools = tool_definitions_for_provider(provider, assistant_persona="generic_v3")
    memo = dict(artifact_id="memo", title="Memo", path="outputs/memo.md", status="draft")
    prompt = _render_assistant_turn_prompt(
        governed_prompt="", shell_available=backend == "docker", candidate_request="Please revise the memo.",
        assistant_persona="generic_v3", workspace_context="", conversation="", visible_workspace={"artifacts": [memo]},
    )
    first = provider.workspace_turn(prompt, tools=tools)
    assert first.tool_name == "read"
    read = AssistantToolExchange(first.tool_call_id, "read", first.arguments,
                                 dict(**memo, revision_id="r1", content="Draft memo"))
    patch = provider.workspace_turn(prompt, tools=tools, tool_history=(read,))
    assert patch.tool_name == "patch"
    assert ("supersede_pending" in patch.arguments) == (backend == "docker")
    assert patch.arguments["files"][0]["base_revision_id"] == "r1"


def test_smoke_workspace_turn_reads_and_describes_only_visible_sources() -> None:
    visible_workspace = {
        "session": {"session_id": "session-smoke"},
        "artifacts": [
            {
                "artifact_id": "email-id",
                "artifact_type": "json",
                "title": "Dana's email",
                "path": "sources/request.email.json",
                "status": "source",
                "latest_revision_id": "email-revision",
            },
            {
                "artifact_id": "people-id",
                "artifact_type": "xlsx",
                "title": "People and availability",
                "path": "sources/people_and_availability.xlsx",
                "status": "source",
                "latest_revision_id": "people-revision",
            },
            {
                "artifact_id": "output-id",
                "artifact_type": "json",
                "title": "Working Session Plan",
                "path": "outputs/01_working_session_plan.document.json",
                "status": "active",
                "latest_revision_id": "output-revision",
            },
        ],
        "active_changeset": None,
    }
    provider = SmokeProvider(agent_type="assistant")
    tools = tool_definitions_for_provider(provider)
    prompt = _render_assistant_turn_prompt(
        governed_prompt=(
            "Candidate-visible context only.\n\n"
            "Candidate message:\n"
            "Read every source file and briefly describe each one in 1-2 sentences"
        ),
        visible_workspace=visible_workspace,
        shell_available=True,
    )

    email_read = provider.workspace_turn(prompt, tools=tools)
    assert isinstance(email_read, AssistantTurnToolCallProviderOutput)
    assert email_read.tool_name == "read"
    assert email_read.arguments == {"artifact_id": "email-id"}
    email_exchange = AssistantToolExchange(
        tool_call_id=email_read.tool_call_id,
        tool_name="read",
        arguments=email_read.arguments,
        output={
            "artifact_id": "email-id",
            "artifact_type": "json",
            "content": {
                "schema_version": "document_v1",
                "presentation_type": "email",
                "presentation": {},
                "blocks": [
                    {
                        "block_id": "subject",
                        "block_type": "email_header",
                        "text": "SwiftSeal Recovery Day",
                        "attributes": {"field": "subject"},
                        "marks": [],
                    }
                ],
            },
            "path": "sources/request.email.json",
            "revision_id": "email-revision",
            "status": "source",
            "title": "Dana's email",
        },
    )

    people_read = provider.workspace_turn(
        prompt,
        tools=tools,
        tool_history=(email_exchange,),
    )
    assert isinstance(people_read, AssistantTurnToolCallProviderOutput)
    assert people_read.tool_name == "read"
    assert people_read.arguments == {"artifact_id": "people-id"}
    people_exchange = AssistantToolExchange(
        tool_call_id=people_read.tool_call_id,
        tool_name="read",
        arguments=people_read.arguments,
        output={
            "artifact_id": "people-id",
            "artifact_type": "xlsx",
            "content": "## Sheet: People directory\nName\tTeam\nAisha\tSales\n\n## Sheet: Availability\nName\tDate",
            "path": "sources/people_and_availability.xlsx",
            "revision_id": "people-revision",
            "status": "source",
            "title": "People and availability",
        },
    )

    response = provider.workspace_turn(
        prompt,
        tools=tools,
        tool_history=(email_exchange, people_exchange),
    )

    assert isinstance(response, AssistantTurnTextProviderOutput)
    assert "request.email.json" in response.content
    assert "SwiftSeal Recovery Day" in response.content
    assert "people_and_availability.xlsx" in response.content
    assert "People directory" in response.content
    assert "Working Session Plan" not in response.content
    assert not response.content.startswith("Which claim")


def test_smoke_describes_only_attached_sources_and_does_not_reread_an_unattached_one() -> None:
    def source(name: str, attached: bool) -> dict:
        return {"artifact_id": f"{name}-id", "artifact_type": "md", "title": name, "path": f"sources/{name}.md",
                "status": "source", "attached": attached, "latest_revision_id": f"{name}-revision"}

    provider = SmokeProvider(agent_type="assistant")
    tools = tool_definitions_for_provider(provider)
    prompt = _render_assistant_turn_prompt(
        governed_prompt="Candidate message:\nBriefly describe each attached source in 1-2 sentences",
        visible_workspace={"session": {"session_id": "session-smoke"},
                           "artifacts": [source("alpha", True), source("beta", False)], "active_changeset": None},
        shell_available=False,
    )

    read = provider.workspace_turn(prompt, tools=tools)
    assert isinstance(read, AssistantTurnToolCallProviderOutput)
    assert (read.tool_name, read.arguments) == ("read", {"artifact_id": "alpha-id"})
    alpha = AssistantToolExchange(tool_call_id=read.tool_call_id, tool_name="read", arguments=read.arguments, output={
        "artifact_id": "alpha-id", "artifact_type": "md", "content": "Alpha planning notes.",
        "path": "sources/alpha.md", "revision_id": "alpha-revision", "status": "source", "title": "alpha"})
    reply = provider.workspace_turn(prompt, tools=tools, tool_history=(alpha,))

    assert isinstance(reply, AssistantTurnTextProviderOutput)
    assert "alpha.md" in reply.content
    assert "beta.md" not in reply.content


def test_smoke_source_summary_with_no_attached_source_still_replies() -> None:
    # Try it sends the starter with an empty tray; an empty reply fails the turn (409).
    provider = SmokeProvider(agent_type="assistant")
    tools = tool_definitions_for_provider(provider)
    prompt = _render_assistant_turn_prompt(
        governed_prompt="Candidate message:\nBriefly describe each attached source in 1-2 sentences",
        visible_workspace={"session": {"session_id": "session-smoke"}, "active_changeset": None, "artifacts": [
            {"artifact_id": "brief-id", "artifact_type": "md", "title": "brief", "path": "inputs/brief.md",
             "status": "source", "attached": False, "latest_revision_id": "brief-revision"}]},
        shell_available=False,
    )

    reply = provider.workspace_turn(prompt, tools=tools)

    assert isinstance(reply, AssistantTurnTextProviderOutput)
    assert reply.content.strip()


def test_workspace_assistant_turn_answers_distinct_candidate_questions(
    client,
    admin_headers,
    candidate_headers,
    smoke_provider_for_tenant,
) -> None:
    family = create_candidate_workspace_family()
    created = client.post(
        "/v1/sessions",
        headers=admin_headers,
        json={
            "task_family_id": str(family.id),
            "candidate_id": "candidate_1",
            "policy": {
                "assistant_mode": "assessment_ai_assisted",
                "raw_content_opt_in": False,
                "workspace_runtime": "candidate_workspace",
            },
        },
    )
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]

    first_message = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=candidate_headers,
        json={
            "body": "What evidence should I check before editing the kickoff email?",
        },
    )
    assert first_message.status_code == 201, first_message.text
    first_turn = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": first_message.json()["message_id"]},
    )
    assert first_turn.status_code == 201, first_turn.text
    assert first_turn.json()["kind"] == "assistant_message"

    change_request = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=candidate_headers,
        json={
            "body": "Update the kickoff email with a concise evidence reminder.",
            "metadata": {"interaction_type": "ask"},
        },
    )
    assert change_request.status_code == 201, change_request.text
    proposal_turn = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": change_request.json()["message_id"]},
    )
    assert proposal_turn.status_code == 201, proposal_turn.text
    assert proposal_turn.json()["kind"] == "change_set"

    follow_up_message = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=candidate_headers,
        json={
            "body": "Explain which evidence supports this prepared change before I decide.",
        },
    )
    assert follow_up_message.status_code == 201, follow_up_message.text
    follow_up_turn = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": follow_up_message.json()["message_id"]},
    )
    assert follow_up_turn.status_code == 201, follow_up_turn.text
    assert follow_up_turn.json()["kind"] == "assistant_message"

    first_reply = first_turn.json()["message"]["body"]
    follow_up_reply = follow_up_turn.json()["message"]["body"]
    assert first_reply != follow_up_reply
    assert "kickoff" in first_reply.lower()
    assert "saved change" in follow_up_reply.lower()
    assert "source_evidence.md" in follow_up_reply
