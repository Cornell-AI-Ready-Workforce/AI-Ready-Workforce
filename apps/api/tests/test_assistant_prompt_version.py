"""Item 34: the Assistant's prompt_pack_version label names one fixed prompt text."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest import mock

from uuid import UUID

import pytest
import yaml

from app.core.config import get_settings
from app.providers.contracts import AssistantToolExchange
from app.providers.workspace_turn_messages import _workspace_messages, _workspace_tool_wire
from app.schemas.simulation import AssistantContextSnapshot, AssistantStageRef
from app.services import assistant, assistant_context, assistant_generic_v3, assistant_interaction
from app.services.assistant import POLICY_PATH, prepare_assistant_reply
from app.services import assistant_html_contracts
from app.services.assistant_changeset_errors import (
    changeset_compile_error_result, participant_edit_conflict_result, refreshed_stale_result, unread_file_result,
)
from app.services.assistant_read_batch import recoverable_read_message
from app.services.candidate_workspace_tool_registry import _DEFINITIONS_BY_NAME, tool_definitions_for_provider
from app.services.candidate_workspace_turn import prompt as workspace_prompt


API_ROOT = Path(__file__).resolve().parents[1]
# Append a new pair when the Assistant's fixed prompt text changes, and set the same label in
# assistant_policy.yaml. Never replace a published label's hash: stored llm_call_records keep it.
# 0.3.6 and earlier predate this pin; 0.3.6 covered several prompt changes after 2026-10-10.
# Separate experiments used 0.3.13 and 0.3.14. Keep their labels distinct from this branch.
ASSISTANT_PROMPT_SHA256 = {
    "0.3.7": "aed708c5651efa198562f7d6c7c6ccb9994a9d181141ceb40956a6479beebd56",
    "0.3.9": "2742b9304e1e6601a30e1be05fc9c5d5c0ee9e13b522cf2b08cb484f7af5b143",
    "0.3.10": "c919130ac29b8661b56b82df1ac8953c54ce01bd6df10e487a200eb6dec660e6",
    "0.3.11": "45ccbcf8ed8d2676c13b665cb588714f04bb0ebd6f29bdb1619018a1a8dc6b9c",
    "0.3.12": "77c26b53ab43b4425e752bfab6c380a00acc7f985ad0f92398d5bda9a54209b1",
    "0.3.15": "e05454f18680a5ed30e9887937d8f44c95f24525f2ede84adacd7442dd194321",
    "0.3.16": "3e0b3ac58ddacd7b9f4218dba20fba56a53ad7065848ca7aeb3031e85c644ff0",
    "0.3.17": "0730ec8a523a20c27b5415daa3754e49278116cb702a4adecdf86659277b07e0",
    "0.3.18": "8807b7af2c408aa9883e08a03b2caa670d873ddbbcf3948bf074ee25c1f849a8",
    "0.3.19": "6106c23c5d74a26095f54618eaa2559a73a37b2307984c44f7c6eadf7eeb6b1d",
    # 0.3.20 tests complete reads before a whole-file write on a separate branch.
    "0.3.21": "3975165a07b3bfe8ffc5da7643c1578ba4e433682fd07deeac1f36c45fe706d9",
    "0.3.31-lab-stale": "6d0a541915384b896c52de427f23f7bb496593e37f82c2b226ed9c3c0dd72716",
    "0.3.32-lab-current-file": "acabe47b66e1a0a03bf7e91264be782a7bb39a442000416e0c0959ab2359a181",
    "0.3.34-lab-current-file-v3": "d7909d65bcf8c07704f7d65441ca2f58ba41492a9950119979e9b4460d627ce8",
    "0.3.45-lab-complete-write": "a0deeea4a450fee6124f301882738212f7a8045620a4a1c190bb4916bda01fe9",
}

# Fixed fixture: every value below is test data, not prompt text.
_ARTIFACTS = [
    {
        "artifact_id": "art_source",
        "artifact_type": "document",
        "title": "Request email",
        "status": "source",
        "latest_revision_id": "rev_source",
        "latest_revision": {"content": "Book a room for six on Friday.", "metadata": {"path": "sources/request.md"}},
    },
    {
        "artifact_id": "art_output",
        "artifact_type": "document",
        "title": "Reply draft",
        "status": "draft",
        "latest_revision_id": "rev_output",
        "latest_revision": {"content": "", "metadata": {"path": "outputs/reply.md"}},
    },
]
_SLOTS = [{"content_mode": "deck_html_v1"}, {"content_mode": "output_html_v1", "profile": "email"}]
_HTML_FILES = [{"content_mode": "source_html_v1", "path": "sources/brief.html"}]
_READS = [{"path": "sources/request.md", "content": "Book a room for six on Friday."}]
# One request per legacy chat budget class: artifact work, detail, comparison, plan, factual.
_REQUESTS = (
    "Please draft the reply.",
    "Give a detailed answer.",
    "Compare the two rooms.",
    "What is your plan?",
    "Which day is it?",
)
_CONTEXT = "Request email: Book a room for six on Friday."
_EXCHANGES = (("Which day?", "Friday."),)
_SURVEY_TEMPLATES = ("tpl_assessment_survey_signal_v1", "tpl_assessment_survey_signal_v1_attempt_2")
_SESSION_ID = UUID(int=0)
_SNAPSHOT = AssistantContextSnapshot(
    session_id=_SESSION_ID, stage_refs=[AssistantStageRef(id="s1", title="Plan", is_current=True)],
)
_QUESTION = {
    "message_id": "msg_question", "tenant_id": "tenant_fixture", "session_id": str(_SESSION_ID),
    "role": "assistant", "created_by_actor": "assistant", "body": "Which room?",
    "metadata": {"interaction_type": "question", "question": {"prompt": "Which room?", "options": [
        {"id": "a", "label": "Room A", "description": "six seats"}, {"id": "b", "label": "Room B"},
    ]}},
}
_ANSWERS = (
    {"body": "Room A", "metadata": {"interaction_type": "question_answer", "question_message_id": "msg_question",
                                    "selected_option_id": "a"}},
    {"body": "Either", "metadata": {"interaction_type": "question_answer", "question_message_id": "msg_question"}},
)
# One source over the per-source budget (truncated) and 22 at the floor (later excerpts omitted).
_LONG_SOURCES = [
    {"title": f"Source {index:02d}", "artifact_type": "document", "status": "source",
     "latest_revision": {"content": "y" * (24_001 if index == 0 else 1_600), "metadata": {}}}
    for index in range(22)
]
_MANIFEST_ARTIFACTS = [
    {"artifact_id": artifact_id, "artifact_type": "document", "title": title, "status": status,
     "latest_revision_id": f"rev_{artifact_id}",
     "latest_revision": {"revision_number": 1, "content_hash": f"hash_{artifact_id}", "content": content,
                         "metadata": {"path": path, "content_mode": mode}}}
    for artifact_id, title, status, path, mode, content in (
        ("art_deck", "Deck", "draft", "outputs/deck.html", "deck_html_v1", '<section data-slide="s1"></section>'),
        ("art_brief", "Brief", "source", "sources/brief.html", "source_html_v1", "<p>Brief</p>"),
        ("art_mail", "Mail", "draft", "outputs/mail.html", "output_html_v1", "<p>Mail</p>"),
    )
]
_CONVERSATION_ITEMS = [
    {"kind": "message", "message": {"message_id": "m1", "role": "candidate", "body": "Book a room."}},
    {"kind": "message", "message": {"message_id": "m2", "role": "assistant", "body": "Which day?"}},
    {"kind": "change_set", "note": "Drafted the reply.", "changeset": {"status": "applied", "summary": "Draft"}},
    {"kind": "change_set", "note": None, "changeset": {"status": "rejected", "summary": "Edit"}},
]


def _prepared_prompt(**kwargs):
    # The provider is call configuration, not prompt text; resolving it would need a tenant row.
    with mock.patch.object(assistant, "get_assistant_provider", lambda **_: None):
        prepared = prepare_assistant_reply("Which day is it?", _CONTEXT, **kwargs)
    assert prepared.prompt is not None
    return [prepared.system_message, prepared.prompt]


def _conversation():
    with mock.patch.object(assistant_interaction.workspace_service, "conversation_items",
                           lambda *_args, **_kwargs: {"items": _CONVERSATION_ITEMS}):
        return assistant_interaction.workspace_conversation(_SESSION_ID, tenant_id="tenant_fixture")


def _workspace_manifest(persona):
    # The manifest builder is the production code; its session, slot and progress reads are fixed here.
    session = mock.Mock(id=_SESSION_ID, tenant_id="tenant_fixture", instrument_snapshot={"assistant_persona": persona})
    progress = [{"key": "deck", "selected_artifact_id": "art_deck"}, {"key": "mail", "selected_artifact_id": "art_mail"}]
    with mock.patch.object(workspace_prompt.session_repository, "get_session", lambda _id: session), \
            mock.patch.object(workspace_prompt, "deck_deliverable_keys", lambda _snapshot: {"deck"}), \
            mock.patch.object(workspace_prompt, "output_deliverable_profiles", lambda _snapshot: {"mail": "email"}), \
            mock.patch("app.services.cowork_brief.cowork_deliverable_progress", lambda *_args, **_kwargs: progress):
        return workspace_prompt._visible_workspace_manifest(
            {"session": {"session_id": str(_SESSION_ID)}, "artifacts": _MANIFEST_ARTIFACTS,
             "active_changeset": {"changeset_id": "cs_1", "status": "pending", "summary": "Draft"}},
            frozenset({"art_brief"}),
        )


def _generic_tool_variants(backend):
    with mock.patch.object(get_settings(), "session_executor_backend", backend):
        return {
            tool.name: tool
            for model in ("gemini/gemini-4-hydrogen", "gpt-5.3-codex")
            for tool in tool_definitions_for_provider(mock.Mock(model=model), assistant_persona="generic_v3")
            if tool != _DEFINITIONS_BY_NAME[tool.name]
        }


def assistant_prompt_fingerprint():
    """Hash the prompt text the Assistant sends, rendered by the production code over a fixed fixture.

    Include both the standard tool definitions and the overrides sent to the generic Assistant.
    Leave out the fallback literals `untitled` and `unknown` and the missing-revision `none`
    in assistant_context.py.
    """
    parts = [
        _prepared_prompt(mode="assessment", recent_exchanges=_EXCHANGES),
        _prepared_prompt(mode="practice"),
        _prepared_prompt(mode="assessment", assistant_persona="generic_v3", company="Fixture Co", conversation="User: Hi."),
        *(_prepared_prompt(mode="assessment_ai_assisted", template_id=template) for template in _SURVEY_TEMPLATES),
    ]
    for slots in ([], _SLOTS, [*_SLOTS, {"content_mode": "output_html_v1", "profile": "deck"}]):
        for shell in (True, False):
            visible = {"deliverable_slots": slots, "artifacts": _HTML_FILES if slots else []}
            parts.extend(
                workspace_prompt._render_prompt(
                    governed_prompt="GOVERNED", visible_workspace=visible, shell_available=shell,
                    candidate_request=request, carried_file_reads=_READS, preloaded_source_pack_reads=_READS,
                )
                for request in _REQUESTS
            )
        parts.append(workspace_prompt._render_prompt(
            governed_prompt="GOVERNED", visible_workspace={"deliverable_slots": slots, "artifacts": _HTML_FILES},
            shell_available=True, candidate_request="Which day is it?", carried_file_reads=_READS,
            preloaded_source_pack_reads=_READS, assistant_persona="generic_v3", workspace_context=_CONTEXT,
            conversation="User: Hi.",
        ))
    for persona in (None, "generic_v3"):
        parts.append(workspace_prompt._render_prompt(
            governed_prompt="GOVERNED", visible_workspace=_workspace_manifest(persona), shell_available=True,
            candidate_request="Which day is it?", assistant_persona=persona, workspace_context=_CONTEXT,
            conversation="User: Hi.",
        ))
        with mock.patch.object(workspace_prompt.workspace_service, "get_message", lambda _id: _QUESTION):
            parts.extend(
                workspace_prompt._assistant_request_content(
                    request_message=request, session_id=_SESSION_ID, tenant_id="tenant_fixture",
                    bound_context_prompt="Friday.", assistant_persona=persona,
                )
                for request in ({"body": "Which day is it?"}, *_ANSWERS)
            )
        parts.append(assistant_context.render_visible_workspace_manifest(_ARTIFACTS, assistant_persona=persona))
        parts.append(assistant_context.render_visible_workspace_manifest([], assistant_persona=persona))
        parts.append(assistant_interaction.open_artifact_line("outputs/reply.md", generic_v3=persona is not None))
    parts.append(assistant_context.render_assistant_context(_SNAPSHOT))
    parts.append(_conversation())
    parts.append(assistant_interaction.HISTORY_TRUNCATED_NOTE)
    parts.extend(assistant_context.render_visible_workspace_context(artifacts) for artifacts in (_ARTIFACTS, [], _LONG_SOURCES))
    parts.append([_workspace_tool_wire(definition) for _, definition in sorted(_DEFINITIONS_BY_NAME.items())])
    for backend in ("docker", "disabled"):
        variants = _generic_tool_variants(backend)
        parts.append([_workspace_tool_wire(definition) for _, definition in sorted(variants.items())])
    for generic in (True, False):
        parts.append(changeset_compile_error_result(
            tool_name="edit", error_code="stale_base_revision", generic_v3=generic,
        ))
    parts.append(unread_file_result("reply.md", 12))
    parts.append(refreshed_stale_result("edit", dict(path="outputs/order.md", revision_id="rev", content="Friday.")))
    for removal in (True, False):
        parts.append(participant_edit_conflict_result("reply.md", "Friday.", removal=removal))
    for code in ("read_paths_invalid", "source_not_attached"):
        parts.append(recoverable_read_message(code, "brief.md"))
    exchange = AssistantToolExchange("call_1", "read", {"path": "sources/request.md"}, {"content": "Friday."})
    parts.append(_workspace_messages("PROMPT", (exchange,), continuation_from="Partial reply", system_message="SYSTEM"))
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@pytest.mark.parametrize(("backend", "tool", "field"), [
    ("docker", "patch", "note"), ("docker", "read", "paths"), ("docker", "edit", "note"), ("docker", "write", "note"),
    ("disabled", "patch", "files"), ("disabled", "edit", "note"), ("disabled", "write", "files"),
])
def test_fingerprint_tracks_generic_tool_fields(monkeypatch, backend, tool, field):
    baseline = assistant_prompt_fingerprint()
    variant = _generic_tool_variants(backend)[tool]
    monkeypatch.delitem(variant.parameters["properties"], field)
    assert assistant_prompt_fingerprint() != baseline


def test_answer_to_stale_file_is_specific_to_the_current_assistant(monkeypatch):
    from app.services import assistant_changeset_errors

    before = assistant_prompt_fingerprint()
    legacy = changeset_compile_error_result(tool_name="write", error_code="stale_base_revision")
    assert "question tool" not in legacy["message"]
    current = changeset_compile_error_result(tool_name="write", error_code="stale_base_revision", generic_v3=True)
    assert "question tool" in current["message"]
    monkeypatch.setattr(assistant_changeset_errors, "_STALE_GENERIC", "Different recovery.")
    assert assistant_prompt_fingerprint() != before


def test_fingerprint_covers_the_instruction_after_a_stale_write(monkeypatch):
    from app.services.assistant_changeset_errors import _CHANGESET_COMPILE_ERROR_MESSAGES

    before = assistant_prompt_fingerprint()
    monkeypatch.setitem(_CHANGESET_COMPILE_ERROR_MESSAGES, "stale_base_revision", "Different recovery.")
    assert assistant_prompt_fingerprint() != before


def test_prompt_pack_version_names_the_prompt_text():
    label = str(yaml.safe_load(POLICY_PATH.read_text(encoding="utf-8"))["prompt_pack_version"])
    assert assistant_prompt_fingerprint() == ASSISTANT_PROMPT_SHA256.get(label), (
        "The Assistant prompt text changed. Set a new prompt_pack_version in assistant_policy.yaml and add "
        "the new label/hash pair to test_assistant_prompt_version.py in the same commit. "
        "Never change a published label's hash."
    )


def test_fingerprint_is_stable_across_processes():
    script = "from tests.test_assistant_prompt_version import assistant_prompt_fingerprint as f; print(f())"
    values = {
        subprocess.run(
            [sys.executable, "-c", script], cwd=API_ROOT, check=True, capture_output=True, text=True,
            env={**os.environ, "PYTHONHASHSEED": seed, "AIW_SESSION_EXECUTOR_BACKEND": backend},
        ).stdout.strip()
        for seed, backend in (("1", "docker"), ("2", "disabled"))
    }
    assert values == {assistant_prompt_fingerprint()}


@pytest.mark.parametrize(("module", "name", "old", "new"), [
    (workspace_prompt, "LEGACY_GROUNDING", "Before", "before"),
    (assistant_generic_v3, "GENERIC_V3_STYLE", "## Style", "## style"),
    (assistant_context, "render_assistant_context", "missing_event_guidance:", "missing_event_guidance;"),
    (workspace_prompt, "_assistant_request_content", "Options offered:", "Options offered;"),
    (assistant_interaction, "HISTORY_TRUNCATED_NOTE", "Earlier", "earlier"),
    (assistant_interaction, "open_artifact_line", "currently has", "currently had"),
    (assistant_interaction, "workspace_conversation", "Assistant [status=", "Assistant [state="),
    (assistant_context, "render_visible_workspace_context", "sources: none", "sources: None"),
    (assistant_context, "render_visible_workspace_context", "[excerpt truncated]", "[excerpt cut]"),
    (assistant_context, "render_visible_workspace_context", "further sources omitted", "further source omitted"),
    (assistant_context, "render_visible_workspace_manifest", "manifest: none", "manifest: None"),
    (workspace_prompt, "_visible_workspace_manifest", '"latest_revision_number"', '"latest_revision_no"'),
    (workspace_prompt, "_visible_workspace_manifest", '"slot_id"', '"slot"'),
])
def test_fingerprint_changes_with_one_prompt_byte(monkeypatch, module, name, old, new):
    """One changed byte in each covered source gives a new value."""
    baseline = assistant_prompt_fingerprint()
    original = getattr(module, name)
    seen = []
    if isinstance(original, str):
        seen.append(old in original)
        monkeypatch.setattr(module, name, original.replace(old, new, 1))
    else:
        def mutated(*args, **kwargs):
            result = original(*args, **kwargs)
            if isinstance(result, dict):
                text = json.dumps(result, sort_keys=True)
                seen.append(old in text)
                return json.loads(text.replace(old, new, 1))
            text = result[0] if isinstance(result, tuple) else result
            seen.append(old in text)
            text = text.replace(old, new, 1)
            return (text, *result[1:]) if isinstance(result, tuple) else text

        monkeypatch.setattr(module, name, mutated)
    assert assistant_prompt_fingerprint() != baseline
    assert any(seen)


def test_fingerprint_ignores_non_prompt_values(monkeypatch):
    baseline = assistant_prompt_fingerprint()
    policy = assistant._load_policy()
    monkeypatch.setattr(assistant, "_load_policy", lambda: {**policy, "prompt_pack_version": "9.9.9", "version": "9.9.9"})
    monkeypatch.setattr(assistant, "_SESSION_CONTEXT_CHAR_BUDGET", assistant._SESSION_CONTEXT_CHAR_BUDGET + 1)
    assert assistant_prompt_fingerprint() == baseline


@pytest.mark.parametrize("key", ["output_contract", "output_deck_contract"])
def test_fingerprint_covers_both_output_profile_contracts(monkeypatch, key):
    baseline = assistant_prompt_fingerprint()
    contracts = assistant_html_contracts._contracts()
    monkeypatch.setattr(assistant_html_contracts, "_contracts", lambda: {**contracts, key: contracts[key] + " "})
    assert assistant_prompt_fingerprint() != baseline
