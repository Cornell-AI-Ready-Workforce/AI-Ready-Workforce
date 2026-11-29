import json

import pytest

from app.providers.contracts import AssistantToolExchange
from app.providers.workspace_turn_messages import _workspace_messages
from app.services.candidate_workspace_turn.prompt import (
    _render_prompt,
)


def test_v3_prompt_assembles_data_and_request_in_order():
    from app.services.assistant import GENERIC_V3_REQUEST_ANCHOR

    context = "WORKSPACE_MARKER\n\n## Conversation, oldest first\nCONTEXT_HEADER_MARKER"
    conversation = "HISTORY_MARKER\n\n## Workspace context\nHISTORY_HEADER_MARKER"
    sources = [{"content": "SOURCE_MARKER"}]
    reads = [{"content": "READ_MARKER"}]
    visible = {"artifacts": [{"artifact_id": "VISIBLE_MARKER"}]}

    prompt = _render_prompt(
        governed_prompt="", workspace_context=context, conversation=conversation, candidate_request="REQUEST_MARKER",
        visible_workspace=visible,
        shell_available=False, assistant_persona="generic_v3",
        preloaded_source_pack_reads=sources, carried_file_reads=reads,
    )
    assert prompt == "\n\n".join([
        "## Workspace context\n" + context,
        "## Shared source files\n" + json.dumps(sources, sort_keys=True),
        "## Current file reads\n" + json.dumps(reads, sort_keys=True),
        "## Visible workspace JSON\n" + json.dumps(visible, sort_keys=True),
        "## Conversation, oldest first\n" + conversation,
        "## Current request\n" + GENERIC_V3_REQUEST_ANCHOR + "\n\nUser message:\nREQUEST_MARKER",
    ])
    previous = -1
    for section, marker in (
        ("## Workspace context", "WORKSPACE_MARKER"),
        ("## Shared source files", "SOURCE_MARKER"),
        ("## Current file reads", "READ_MARKER"),
        ("## Visible workspace JSON", "VISIBLE_MARKER"),
        ("## Conversation, oldest first", "HISTORY_MARKER"),
        ("## Current request", "REQUEST_MARKER"),
    ):
        assert previous < prompt.index(section, previous + 1) < prompt.index(marker)
        assert prompt.count(marker) == 1
        previous = prompt.index(marker)
    assert prompt.endswith("REQUEST_MARKER")


@pytest.mark.parametrize(("persona", "headings"), [
    ("generic_v3", ("## Shared source files", "## Current file reads", "## Visible workspace JSON")),
    ("legacy", (
        "Preloaded immutable attempt source pack files:",
        "Carried current file reads:",
        "Visible workspace context JSON:",
    )),
])
def test_workspace_prompt_keeps_unicode_in_model_facing_json(persona, headings):
    text = "μ é – ’"
    read = {"path": "outputs/plan.md", "content": text}
    prompt = _render_prompt(
        governed_prompt="", workspace_context="", conversation="", candidate_request="Revise the plan.",
        visible_workspace={"artifacts": [{"title": text}]},
        shell_available=False, assistant_persona=persona,
        preloaded_source_pack_reads=[{"path": "sources/brief.md", "content": text}],
        carried_file_reads=[read],
    )
    source_json, carried_json, visible_json = (
        prompt.split(heading + "\n", 1)[1].split("\n\n", 1)[0] for heading in headings
    )
    exchange = AssistantToolExchange("call_read", "read", {"path": read["path"]}, read)
    live_json = _workspace_messages(prompt, (exchange,))[-1]["content"]

    assert carried_json == f"[{live_json}]"
    assert f'"content": "{text}"' in live_json
    assert f'"content": "{text}"' in source_json
    assert f'"title": "{text}"' in visible_json
