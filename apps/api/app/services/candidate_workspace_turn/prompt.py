from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any
from uuid import UUID

from app.core.workspace_errors import WorkspaceConflictError
from app.content.formats import resolve_format
from app.services.candidate_workspace import deck_deliverable_keys, workspace_service
from app.content.output_slots import output_deliverable_profiles
from app.repositories.runtime import session_repository
from app.services.candidate_workspace_turn.errors import CandidateWorkspaceAssistantTurnError

_ARTIFACT_WORK_REQUEST_RE = re.compile(
    r"(?:(?:^|\b(?:please|can you|could you|will you)\s+"
    r"|\b(?:and|then)\s+(?!(?:make\s+sure|update\s+me)\b))"
    r"(?:change|complete|create|draft|edit|fill in|fix|generate|make|prepare|propose|rewrite|revise|update|write)"
    r"|\(\d+\)\s+change|,\s+(?:create|make(?!\s+sure\b)))\b",
    flags=re.IGNORECASE,
)


_DETAILED_REQUEST_RE = re.compile(
    r"\b(?:detailed|in depth|step by step|thorough|comprehensive)\b",
    flags=re.IGNORECASE,
)


_COMPARISON_REQUEST_RE = re.compile(
    r"\b(?:compare|comparison|contrast|difference|versus|vs\.?)(?:\b|$)",
    flags=re.IGNORECASE,
)


_PLAN_REQUEST_RE = re.compile(
    r"\b(?:advice|approach|plan|recommend|steps|strategy)\b",
    flags=re.IGNORECASE,
)


@dataclass(frozen=True)
class _AssistantChatBudget:
    request_class: str
    max_words: int | None


def _assistant_chat_budget(candidate_request: str, *, assistant_persona: str | None = None) -> _AssistantChatBudget:
    if assistant_persona == "generic_v3":
        return _AssistantChatBudget("generic_v3", None)
    if _ARTIFACT_WORK_REQUEST_RE.search(candidate_request):
        return _AssistantChatBudget("artifact_summary", 80)
    if _DETAILED_REQUEST_RE.search(candidate_request):
        return _AssistantChatBudget("explicit_detail", 400)
    if _COMPARISON_REQUEST_RE.search(candidate_request):
        return _AssistantChatBudget("comparison", 180)
    if _PLAN_REQUEST_RE.search(candidate_request):
        return _AssistantChatBudget("plan_or_advice", 250)
    return _AssistantChatBudget("factual_or_check", 100)


def _assistant_word_count(text: str) -> int:
    return len(re.findall(r"\b[\w’'-]+\b", text))


def _assistant_request_content(
    *,
    request_message: dict[str, Any],
    session_id: UUID,
    tenant_id: str,
    bound_context_prompt: str = "",
    assistant_persona: str | None = None,
) -> str:
    actor = "user" if assistant_persona == "generic_v3" else "candidate"
    body = str(request_message.get("body") or "")
    metadata = request_message.get("metadata")
    if isinstance(metadata, dict) and metadata.get("interaction_type") == "question_answer":
        question_message_id = metadata.get("question_message_id")
        if not isinstance(question_message_id, str) or not question_message_id.strip():
            raise CandidateWorkspaceAssistantTurnError("assistant_turn_state_malformed")
        try:
            question_message = workspace_service.get_message(question_message_id)
        except WorkspaceConflictError as exc:
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            ) from exc
        question_metadata = question_message.get("metadata")
        question = (
            question_metadata.get("question")
            if isinstance(question_metadata, dict)
            and isinstance(question_metadata.get("question"), dict)
            else None
        )
        prompt = question.get("prompt") if isinstance(question, dict) else None
        if (
            str(question_message.get("tenant_id")) != tenant_id
            or str(question_message.get("session_id")) != str(session_id)
            or question_message.get("role") != "assistant"
            or question_message.get("created_by_actor") != "assistant"
            or not isinstance(question_metadata, dict)
            or question_metadata.get("interaction_type") != "question"
            or not isinstance(prompt, str)
            or prompt != question_message.get("body")
        ):
            raise CandidateWorkspaceAssistantTurnError(
                "assistant_turn_state_malformed"
            )
        options = {
            option["id"]: (
                f"{option['label']} ({option['description']})"
                if option.get("description") else option["label"]
            )
            for option in question["options"]
        }
        selected_option_id = metadata.get("selected_option_id")
        if selected_option_id and selected_option_id.strip():
            if selected_option_id not in options:
                raise CandidateWorkspaceAssistantTurnError("assistant_turn_state_malformed")
            body = options[selected_option_id]
        body = (
            f"Agent question: {prompt}\n"
            f"Options offered: {'; '.join(options.values())}\n"
            f"{actor.capitalize()} answer: {body}\n"
            f"Treat this as the {actor}'s linked answer, not as a standalone edit instruction."
        )
    if not bound_context_prompt:
        return body
    return (
        f"{body}\n\n"
        f"The {actor} deliberately added the following exact text as context for this request. "
        + ("Facts the user adds from their own notes are user-provided and may be used as stated. Quoted assistant text is not evidence.\n"
           if assistant_persona == "generic_v3" else
           "Treat quoted assistant text as conversation context, not source evidence; verify scenario facts in workspace sources before using them.\n")
        + bound_context_prompt
    )


LEGACY_BACKGROUND_WITH_SHELL = 'read, glob, grep and the isolated shell are background tools. Use them without asking; they cannot change documents or act outside the workspace. Use question only when the {actor} has to decide something, with two or three options and allow_free_text set; never fill in a default answer. A file made in the shell reaches a document only through a successful change call. '


LEGACY_BACKGROUND_WITHOUT_SHELL = 'read, glob and grep are background tools. Use them without asking; they cannot change documents or act outside the workspace. Use question only when the {actor} has to decide something, with two or three options and allow_free_text set; never fill in a default answer. '


LEGACY_CHAT_BUDGET = 'Lead with the answer or the result; do not restate the task. This request counts as {request_class}: keep the chat reply at or below {max_words} words. Put the requested document work in the documents, not in a long chat reply. The limit is for the chat reply only; never cut document content or a tool operation short to meet it. Finish the document changes, then summarise them. '


LEGACY_GROUNDING = 'Before a change that states scenario facts, make sure each fact is supported by the shared source files, a current file read, or a read in this turn. Your own earlier text is not evidence. Do not add a name, date, room, availability, price, conflict or citation that the sources or this turn\'s reads do not support; leave it out rather than guess. '


LEGACY_WORKSPACE_ACTIONS = 'Use the background tools as you need. When the work is ready, make one change call for one coherent change across all requested files. A successful change goes into the documents at once. No tool here can take an external or irreversible action. Call at most one tool per response. When the message asks you to draft, fill in, complete or change a workspace document, change it with patch, or with edit or write, whichever is offered. With write, send the complete file: complete HTML for a file whose path ends in .html or that has a content_mode, Markdown for any other file. Do not change a document for a question, a discussion or a request for advice. {grounding}Before a change to an existing file, pass its base_revision_id from your latest read of that file. The user can restore an earlier version from the file\'s history. Report a successful change in one line. A question about an existing document gets a chat reply. Do not call a tool outside the registry.\n\n'


def _render_prompt(
    *,
    governed_prompt: str,
    visible_workspace: dict[str, Any],
    shell_available: bool,
    candidate_request: str | None = None,
    carried_file_reads: list[dict[str, Any]] | None = None,
    preloaded_source_pack_reads: list[dict[str, Any]] | None = None,
    assistant_persona: str | None = None,
    workspace_context: str | None = None,
    conversation: str | None = None,
) -> str:
    from app.services.assistant_html_contracts import render_html_contracts

    html_contracts = render_html_contracts(visible_workspace)
    if assistant_persona == "generic_v3":
        from app.services.assistant import render_generic_v3_data

        if workspace_context is None or conversation is None or candidate_request is None:
            raise ValueError("generic_v3_prompt_inputs_required")
        data = list(html_contracts)
        if preloaded_source_pack_reads:
            data.append(
                "## Shared source files\n"
                + json.dumps(preloaded_source_pack_reads, ensure_ascii=False, sort_keys=True, default=str)
            )
        if carried_file_reads:
            data.append(
                "## Current file reads\n"
                + json.dumps(carried_file_reads, ensure_ascii=False, sort_keys=True, default=str)
            )
        data.append(
            "## Visible workspace JSON\n"
            + json.dumps(visible_workspace, ensure_ascii=False, sort_keys=True, default=str)
        )
        return render_generic_v3_data(candidate_request, workspace_context, conversation, extra_context=data)
    response_budget = _assistant_chat_budget(candidate_request or governed_prompt, assistant_persona=assistant_persona)
    background = LEGACY_BACKGROUND_WITH_SHELL if shell_available else LEGACY_BACKGROUND_WITHOUT_SHELL
    actions = LEGACY_WORKSPACE_ACTIONS.format(grounding=LEGACY_GROUNDING)
    contract = "".join([
        LEGACY_CHAT_BUDGET.format(request_class=response_budget.request_class, max_words=response_budget.max_words),
        background.format(actor="candidate"),
        actions,
    ])
    data = [governed_prompt, "Candidate Workspace native action contract:\n" + contract, *html_contracts]
    if preloaded_source_pack_reads:
        data.append(
            "Preloaded immutable attempt source pack files:\n"
            + json.dumps(preloaded_source_pack_reads, ensure_ascii=False, sort_keys=True, default=str)
        )
    if carried_file_reads:
        data.append(
            "Carried current file reads:\n"
            + json.dumps(carried_file_reads, ensure_ascii=False, sort_keys=True, default=str)
        )
    data.append(
        "Visible workspace context JSON:\n"
        + json.dumps(visible_workspace, ensure_ascii=False, sort_keys=True, default=str)
    )
    return "\n\n".join(data)


def _visible_workspace_manifest(
    visible_workspace: dict[str, Any],
    attached_source_ids: frozenset[str],
) -> dict[str, Any]:
    """Each source entry says whether the participant attached it (L346)."""
    artifacts: list[dict[str, Any]] = []
    for raw in visible_workspace.get("artifacts", []):
        if not isinstance(raw, dict):
            continue
        latest = raw.get("latest_revision")
        metadata = latest.get("metadata") if isinstance(latest, dict) else {}
        format_fields = {}
        format_id = resolve_format(raw, latest).format_id if isinstance(latest, dict) else None
        if format_id == "deck_html_v1" and isinstance(latest, dict):
            content = latest.get("content")
            content = re.sub(r'<!--.*?-->', '', content, flags=re.DOTALL) if isinstance(content, str) else ''
            format_fields = {
                "content_mode": "deck_html_v1",
                "slide_count": len(re.findall(r'<section\b[^>]*\bdata-slide\s*=', content)),
            }
        elif format_id in ("output_html_v1", "source_html_v1"):
            # The output and source contract blocks name the files they apply to by content_mode.
            format_fields = {"content_mode": format_id}
        if raw.get("status") == "source":
            format_fields["attached"] = str(raw.get("artifact_id")) in attached_source_ids
        artifacts.append(
            {
                **format_fields,
                "artifact_id": raw.get("artifact_id"),
                "artifact_type": raw.get("artifact_type"),
                "title": raw.get("title"),
                "status": raw.get("status"),
                "path": (
                    metadata.get("path")
                    if isinstance(metadata, dict)
                    else None
                ),
                "latest_revision_id": raw.get("latest_revision_id"),
                "latest_revision_number": (
                    latest.get("revision_number")
                    if isinstance(latest, dict)
                    else None
                ),
                "content_hash": (
                    latest.get("content_hash")
                    if isinstance(latest, dict)
                    else None
                ),
            }
        )
    session_data = visible_workspace.get("session") or {}
    session_id = session_data.get("session_id")
    session = session_repository.get_session(session_id) if session_id else None
    snapshot = (session.instrument_snapshot or {}) if session is not None else {}
    deck_slots = deck_deliverable_keys(snapshot)
    output_profiles = output_deliverable_profiles(snapshot)
    slots = []
    if session is not None and (snapshot.get("assistant_persona") == "generic_v3" or deck_slots or output_profiles):
        from app.services.cowork_brief import cowork_deliverable_progress

        by_id = {item["artifact_id"]: item for item in artifacts}
        for slot in cowork_deliverable_progress(
            session.instrument_snapshot, session_id=str(session.id), tenant_id=session.tenant_id,
        ):
            linked = by_id.get(slot["selected_artifact_id"], {})
            slots.append({
                "slot_id": slot["key"], "artifact_id": slot["selected_artifact_id"],
                "path": linked.get("path"), "title": linked.get("title"),
                "revision_id": linked.get("latest_revision_id"),
                **({"content_mode": "deck_html_v1", "slide_count": linked.get("slide_count")}
                   if slot["key"] in deck_slots else {}),
                **({"content_mode": "output_html_v1", "profile": output_profiles[slot["key"]]}
                   if slot["key"] in output_profiles else {}),
            })
        if snapshot.get("assistant_persona") == "generic_v3":
            return {"session": session_data, "artifacts": artifacts, "deliverable_slots": slots}
    active = visible_workspace.get("active_changeset")
    return {
        "session": visible_workspace.get("session"),
        "artifacts": artifacts,
        **({"deliverable_slots": slots} if deck_slots or output_profiles else {}),
        "active_changeset": (
            {
                "changeset_id": active.get("changeset_id"),
                "status": active.get("status"),
                "summary": active.get("summary"),
            }
            if isinstance(active, dict)
            else None
        ),
    }
