from __future__ import annotations

import json
import re
import time
from typing import Any, Literal

from app.providers.contracts import (
    AssistantProvider,
    AssistantToolDefinition,
    AssistantToolExchange,
    AssistantTurnProviderOutput,
    AssistantTurnTextProviderOutput,
    AssistantTurnToolCallProviderOutput,
    CoDesignProvider,
    EvaluatorProvider,
    ProgressSink,
    ProviderOutput,
    QuickRetryPolicy,
)
from app.providers.llm_call_context import LLMCallContext
from app.providers.smoke_html_edits import (
    HTML_MODES, element_hunk, html_mode, prompt_element_chip as _smoke_element_chip, window_hunk,
)
from app.providers.smoke_reads import (
    chip_target, matching_read as _smoke_matching_read, read_window, refused_change,
    source_descriptions as _smoke_source_descriptions,
)


AgentType = Literal["codesign", "assistant", "evaluator"]
_CHANGESET_WORKSPACE_CONTEXT_MARKER = "Visible workspace context JSON:\n"
_CHANGESET_READ_ONLY_STATUSES = frozenset({"read_only", "source", "generated_evidence"})


def _line_value(prompt: str, label: str) -> str | None:
    prefix = f"{label}:"
    for line in prompt.splitlines():
        if line.startswith(prefix):
            value = line.split(":", 1)[1].strip()
            return value or None
    return None


def _context_bullet_value(prompt: str, label: str) -> str | None:
    match = re.search(rf"^\s*-\s*{re.escape(label)}:\s*(.+)$", prompt, flags=re.MULTILINE)
    if not match:
        return None
    value = match.group(1).strip()
    return value if value and value.lower() != "unknown" else None


def _section_value(prompt: str, label: str) -> str | None:
    marker = f"{label}:\n"
    start = prompt.find(marker)
    if start < 0:
        return None
    remainder = prompt[start + len(marker):]
    value = remainder.split("\n\n", 1)[0].strip()
    return value or None

def _workspace_request(prompt: str) -> str:
    return _section_value(prompt, "Candidate message") or _section_value(prompt, "User message") or ""


def _material_list(value: str | None) -> str:
    if not value or value.strip().lower() in {"none", "unknown"}:
        return "the visible materials"
    materials: list[str] = []
    seen: set[str] = set()
    for raw_item in value.split(","):
        item = raw_item.strip()
        if not item:
            continue
        if ":" in item:
            left, right = (part.strip() for part in item.split(":", 1))
            item = right if right else left
        key = item.lower()
        if key in seen:
            continue
        seen.add(key)
        materials.append(item)
    return ", ".join(materials) if materials else "the visible materials"


def _smoke_workspace_context(prompt: str) -> dict[str, Any]:
    if "## Visible workspace JSON\n" in prompt:
        raw_workspace = prompt.split("## Visible workspace JSON\n", 1)[1]
        raw_workspace = raw_workspace.split("\n\n## Conversation, oldest first\n", 1)[0]
    else:
        _, marker, raw_workspace = prompt.rpartition(_CHANGESET_WORKSPACE_CONTEXT_MARKER)
        if not marker:
            return {}
    try:
        visible_workspace = json.loads(raw_workspace.strip())
    except json.JSONDecodeError:
        return {}
    return visible_workspace if isinstance(visible_workspace, dict) else {}


def _smoke_visible_source_label(prompt: str) -> str:
    artifacts = _smoke_workspace_context(prompt).get("artifacts")
    candidates = artifacts if isinstance(artifacts, list) else []
    for artifact in candidates:
        if not isinstance(artifact, dict):
            continue
        if str(artifact.get("status") or "").strip() not in {"read_only", "source"}:
            continue
        path = str(artifact.get("path") or "").strip()
        title = str(artifact.get("title") or "").strip()
        label = path.rsplit("/", 1)[-1] if path else title
        if label:
            return label
    return "the visible source file"


def _smoke_ai_assisted_assistant_hint(prompt: str) -> str:
    stage_title = _context_bullet_value(prompt, "current_stage_title") or "current stage"
    stage_instructions = _context_bullet_value(prompt, "current_stage_instructions")
    materials = _material_list(_context_bullet_value(prompt, "materials"))
    candidate_message = _workspace_request(prompt).lower()
    missing = _context_bullet_value(prompt, "missing_expected_events")
    missing_clause = (
        f" One open process check is around {missing}; close it only if it is relevant to your current claim."
        if missing and missing != "none"
        else ""
    )
    instruction_clause = f" Stage instruction: {stage_instructions.rstrip('.')}." if stage_instructions else ""
    if any(
        phrase in candidate_message
        for phrase in ("before i approve", "proposed change", "prepared change")
    ):
        source_label = _smoke_visible_source_label(prompt)
        return (
            "The saved change adds the requested evidence reminder without a new source claim. "
            f"Compare the saved change with {source_label}."
        )
    if "kickoff" in candidate_message and any(
        term in candidate_message for term in ("evidence", "source", "verify", "check")
    ):
        source_label = _smoke_visible_source_label(prompt)
        return (
            f"Before editing the kickoff email, check {source_label} for the recipient, requested next step, and every "
            "factual claim or date you plan to include. If a detail is not in that source, mark it as an assumption "
            "instead of adding it as fact."
        )
    if any(term in candidate_message for term in ("dedupe", "duplicate", "clean", "sql", "query")):
        return (
            f"For {stage_title}, treat cleaning as a reproducible check: compare raw rows with the respondent grain, "
            f"then rerun any subgroup summary on the cleaned set. Use {materials} as the source list, and share a draft query "
            f"if you want help debugging syntax or joins.{missing_clause}"
        )
    if any(term in candidate_message for term in ("plan", "critique", "dashboard", "trust")):
        return (
            f"Your plan should treat the dashboard as a claim to test, not a source of truth. In {stage_title}, choose 2-3 checks "
            f"from {materials}: source counts, scale direction, and a subgroup comparison after cleaning.{instruction_clause}"
        )
    return (
        f"Which claim are you trying to validate in {stage_title}? Pick one visible source pair from {materials}, "
        f"state the check you will run, and keep the conclusion in your own words after you verify it.{missing_clause}"
    )


def _smoke_workspace_target(
    prompt: str,
    tool_history: tuple[AssistantToolExchange, ...] | None = None,
) -> dict[str, Any]:
    visible_workspace = _smoke_workspace_context(prompt)
    artifacts = visible_workspace.get("artifacts")
    candidates = artifacts if isinstance(artifacts, list) else []
    writable = [
        artifact
        for artifact in candidates
        if isinstance(artifact, dict)
        and str(artifact.get("status") or "").strip()
        not in _CHANGESET_READ_ONLY_STATUSES
    ]
    if chip := _smoke_element_chip(prompt):
        return chip_target(writable, chip, tool_history)
    candidate_message = _workspace_request(prompt).lower()
    message_tokens = set(re.findall(r"[a-z0-9]+", candidate_message))

    def relevance(artifact: dict[str, Any]) -> int:
        metadata = artifact.get("metadata")
        metadata_path = (
            str(metadata.get("path") or "") if isinstance(metadata, dict) else ""
        )
        reference = " ".join(
            (
                str(artifact.get("title") or ""),
                str(artifact.get("artifact_type") or ""),
                str(artifact.get("path") or ""),
                metadata_path,
            )
        ).lower()
        return len(message_tokens.intersection(re.findall(r"[a-z0-9]+", reference)))

    return max(writable, key=relevance, default={})


def _smoke_visible_sources(prompt: str) -> list[dict[str, Any]]:
    artifacts = _smoke_workspace_context(prompt).get("artifacts")
    return [
        artifact
        for artifact in (artifacts if isinstance(artifacts, list) else [])
        if isinstance(artifact, dict)
        and str(artifact.get("status") or "").strip() in {"read_only", "source"}
        and str(artifact.get("artifact_id") or "").strip()
        and artifact.get("attached") is not False
    ]


def _smoke_file_arguments(schema: dict[str, Any], title: str, **file: Any) -> dict[str, Any]:
    summary = f"Update {title}"
    return {
        "summary": summary,
        **({"note": summary} if "note" in schema["required"] else {}),
        "rationale": "Prepare a deterministic revision for candidate review and approval.",
        "files": [file],
        **({"supersede_pending": False} if "supersede_pending" in schema["properties"] else {}),
    }


def _smoke_patch_arguments(
    target: dict[str, Any],
    read_output: dict[str, Any],
    *,
    schema: dict[str, Any],
    element_id: str | None = None,
) -> dict[str, Any] | None:
    content = read_output.get("content")
    path = str(read_output.get("path") or "").strip()
    revision_id = str(read_output.get("revision_id") or "").strip()
    if not path or not revision_id:
        return None
    title = str(read_output.get("title") or target.get("title") or path).strip()
    if not isinstance(content, str) or not content:
        return None
    if mode := html_mode(read_output):
        hunk = (window_hunk(content, target.get("quote")) if read_output.get("window")
                else element_hunk(content, mode, element_id))
        if hunk is None:
            return None
    else:
        hunk = {"old_text": content, "new_text": f"{content.rstrip()}\n\nSmoke-provider draft update."}
    return _smoke_file_arguments(schema, title, path=path, base_revision_id=revision_id, hunks=[hunk])


def _json_line_value(prompt: str, label: str) -> Any:
    raw = _line_value(prompt, label)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


class SmokeProvider(CoDesignProvider, AssistantProvider, EvaluatorProvider):
    """Dev-only deterministic provider for live-path smoke gates.

    It exercises provider-backed feedback, JSON parsing, conformance checks,
    async jobs, and report persistence without depending on external model
    routing or a nested local CLI process.
    """

    def __init__(self, *, agent_type: AgentType) -> None:
        self.agent_type = agent_type
        self.model = f"smoke-{agent_type}-v1"

    def _output(self, content: str) -> ProviderOutput:
        started = time.perf_counter_ns()
        return ProviderOutput(
            content=content,
            model=self.model,
            provider="smoke",
            latency_ms=max(1, int((time.perf_counter_ns() - started) / 1_000_000)),
        )

    def evaluate_structured(self, prompt: str, *, response_schema: dict[str, Any],
                            context: LLMCallContext,
                            reasoning_effort: str | None = None, system_message: str | None = None,
                            request_timeout_seconds: float | None = None,
                            max_retries: int | None = None, num_retries: int | None = None,
                            retry_policy: QuickRetryPolicy | None = None) -> ProviderOutput:
        if context.purpose.startswith("feedback_assistant_"):
            return self._feedback_output(prompt, context.purpose, response_schema)
        raise RuntimeError("smoke_moves_purpose_unsupported")

    def generate_variant(self, prompt: str, *, context: LLMCallContext | None = None) -> ProviderOutput:
        return self._output("Smoke provider is configured for local gate verification.")

    def generate_rubric(self, prompt: str, *, context: LLMCallContext | None = None) -> ProviderOutput:
        return self._output("Smoke provider is configured for local gate verification.")

    def _feedback_output(self, prompt, purpose, schema):
        did_well_text = "You asked the AI to check the room list before it wrote the plan."
        advice_text = "Name one value and the source to check it against next time."
        reason_text = "This step gives the AI the facts it needs for the plan."
        message_text = "The plan lists a room count. Check it against the rooms sheet before you use it."
        action_text = "Open your plan and your email after the last AI change and read both before you submit."
        chat_text = "Your message asked the AI to check the room count, and the plan kept the same count after that reply. The tip under Diligence shows one way to name the value and the source."
        data = json.loads(prompt.split("## Evidence\n", 1)[1].split("\n## Task", 1)[0])
        if purpose == "feedback_assistant_tip_check":
            return self._output(json.dumps({"checks": [dict(move_id=tip["move_id"],
                rule_met="not_applicable" if tip["kind"] == "action" else "pass",
                meaning_supported="not_applicable", options_allowed="not_applicable", gap_exists="not_applicable",
                failed_conditions=[], evidence_refs=[]) for tip in data["tips"]]}))
        if purpose == "feedback_assistant_tip_repair":
            return self._output(json.dumps({"tips": [item["tip"] for item in data["failed_tips"]]}))
        if purpose == "feedback_assistant_chat":
            reply = dict.fromkeys(schema["required"])
            reply.update(answer=chat_text, evidence_refs=[], move_ids=[], branch="in_scope")
            return self._output(json.dumps(reply))
        if "dimension" not in data:
            if "plan_items" in data:
                return self._output(json.dumps(dict(deliverable_quality=dict(did_well=[], improve=[]), review_conflicts=[])))
            return self._output(json.dumps(dict(summary=dict(
                strengths=data["did_well"][0]["line"] if data["did_well"] else None,
                where_to_grow=data["improve"][0]["line"] if data["improve"] else None))))
        card = {"did_well": [], "improve": []}
        selected = {tip["move_id"]: tip for tip in data["selected_tips"]}
        for move in data["moves"]:
            if move["move_id"] not in data["eligible_move_ids"]:
                continue
            kind = "did_well" if move["made"] else "improve"
            rows = card[kind]
            if kind == "improve" and move["move_id"] not in selected:
                continue
            quote = move["quote"] if move["made"] else None
            line = did_well_text if move["made"] else action_text if move["move_id"] == "diligence.reads_final_version" else advice_text
            rows.append(dict(move_id=move["move_id"],
                line=line,
                closest_sentence_id=None, quote=quote, why=reason_text, fact_ref=None))
        # L138: a 'names a gap' tip points at the wrong plan item in priority_ref, as the real model is told to.
        tips = [dict(move_id=tip["move_id"], kind=tip["kind"],
                     message=(message_text.removesuffix('.') + ' for ' + tip["move_id"].split('.')[1].replace('_', ' ') + '.') if tip["kind"] == "message" else None,
                     action=action_text if tip["kind"] == "action" else None,
                     priority_reason=reason_text, fact_refs=[],
                     plan_item_id=tip.get("priority_ref") if tip["move_id"] == "discernment.names_a_gap" else None)
                for tip in selected.values()]
        return self._output(json.dumps(dict(card=card, tips=tips, review_conflicts=[])))

    def contextual_hint(self, prompt: str, *, context: LLMCallContext | None = None) -> ProviderOutput:
        if "embedded in this assessment" in prompt:
            return self._output(_smoke_ai_assisted_assistant_hint(prompt))
        if "practice mode" in prompt:
            return self._output(
                (
                    "Correct: you are checking the evidence before writing. Risky: treating a dataset or AI summary as "
                    "clean without a verification step. Missing: a short note on assumptions. Next step: run one check, "
                    "record what changed, then draft in your own words."
                ),
            )
        return self._output(
            (
                "Check one source-backed claim, name the assumption behind it, and write the recommendation in your own "
                "words without copying a suggested conclusion."
            ),
        )

    def transcribe_audio(
        self,
        audio_bytes: bytes,
        *,
        audio_format: str,
        context: LLMCallContext,
    ) -> ProviderOutput:
        raise RuntimeError("provider_smoke_audio_transcription_unsupported")

    def workspace_turn(
        self,
        prompt: str,
        *,
        tools: tuple[AssistantToolDefinition, ...] = (),
        tool_history: tuple[AssistantToolExchange, ...] = (),
        continuation_from: str | None = None,
        system_message: str | None = None,
        context: LLMCallContext | None = None,
        retry_policy: QuickRetryPolicy | None = None,
        progress: ProgressSink | None = None,
    ) -> AssistantTurnProviderOutput:
        candidate_message = _workspace_request(prompt).strip()
        lowered = candidate_message.lower()
        discussion_only = lowered.startswith((
            "about the proposed change", "before i approve", "describe ", "explain ", "tell me ",
            "what ", "why ", "how ", "which ", "where ",
        ))
        edit_requested = re.search(
            r"\b(add|append|change|edit|fix|remove|replace|revise|rewrite|shorten|tighten|update)\b", lowered,
        ) is not None
        available_tools = {tool.name: tool.parameters for tool in tools}
        new_html_path = re.search(r"(?<![\w/])([\w/-]+\.html)\b", candidate_message)
        if (
            "write" in available_tools
            and not discussion_only
            and re.search(r"\b(create|start)\b", lowered)
            and new_html_path is not None
            and any(slot.get("content_mode") in HTML_MODES
                    for slot in _smoke_workspace_context(prompt).get("deliverable_slots", []))
            and not any(exchange.tool_name == "write" for exchange in tool_history)
        ):
            path = new_html_path[1]
            if not any(artifact.get("path") == path
                       for artifact in _smoke_workspace_context(prompt).get("artifacts", [])):
                return AssistantTurnToolCallProviderOutput(
                    kind="tool_call",
                    tool_name="write",
                    arguments=_smoke_file_arguments(available_tools["write"], path, path=path, content=""),
                    tool_call_id=f"smoke-{len(tool_history)}-write",
                    model=self.model,
                    provider="smoke",
                    latency_ms=1,
                )
        source_summary_requested = (
            "source" in lowered
            and any(term in lowered for term in ("describe", "summarize", "summary"))
            and any(term in lowered for term in ("all", "each", "every"))
        )
        if source_summary_requested and "read" in available_tools and (sources := _smoke_visible_sources(prompt)):
            for source in sources:
                if _smoke_matching_read(source, tool_history) is not None:
                    continue
                return AssistantTurnToolCallProviderOutput(
                    kind="tool_call",
                    tool_name="read",
                    arguments={"artifact_id": str(source["artifact_id"])},
                    tool_call_id=f"smoke-{len(tool_history)}-read",
                    model=self.model,
                    provider="smoke",
                    latency_ms=1,
                )
            return AssistantTurnTextProviderOutput(
                kind="assistant_message",
                content=_smoke_source_descriptions(sources, tool_history),
                model=self.model,
                provider="smoke",
                latency_ms=1,
            )
        if (
            edit_requested
            and not discussion_only
            and {"read", "patch"} <= available_tools.keys()
        ):
            target = _smoke_workspace_target(prompt, tool_history)
            target_id = str(target.get("artifact_id") or "").strip()
            if target_id:
                read_output, offset = read_window(target, tool_history)
                tool_name = "read"
                arguments: dict[str, Any] = {"artifact_id": target_id}
                refused = refused_change(tool_history)  # a refused change ends the turn with a reply
                patch_arguments = read_output and not refused and _smoke_patch_arguments(
                    target, read_output, schema=available_tools["patch"], element_id=target.get("element_id"))
                if not patch_arguments and offset and not refused:
                    arguments["offset"] = offset  # the window does not hold the element yet: read on
                elif read_output is not None:
                    if not patch_arguments:
                        content = _smoke_ai_assisted_assistant_hint(prompt)
                        return AssistantTurnTextProviderOutput(
                            kind="assistant_message",
                            content=content,
                            model=self.model,
                            provider="smoke",
                            latency_ms=1,
                        )
                    tool_name = "patch"
                    arguments = patch_arguments
                return AssistantTurnToolCallProviderOutput(
                    kind="tool_call",
                    tool_name=tool_name,
                    arguments=arguments,
                    tool_call_id=f"smoke-{len(tool_history)}-{tool_name}",
                    model=self.model,
                    provider="smoke",
                    latency_ms=1,
                )
        content = _smoke_ai_assisted_assistant_hint(prompt)
        return AssistantTurnTextProviderOutput(
            kind="assistant_message",
            content=content,
            model=self.model,
            provider="smoke",
            latency_ms=1,
        )

    def annotate_segments(self, prompt: str, *, context: LLMCallContext | None = None,
                          request_timeout_seconds: float | None = None,
                          max_retries: int | None = None, num_retries: int | None = None) -> ProviderOutput:
        messages = _json_line_value(prompt, "CANDIDATE_MESSAGES_JSON")
        return self._output(json.dumps({"messages": [
            {"message_id": message["message_id"], "segments": [{
                "span_text": message["text"], "function": "Inform",
                "attributes": dict.fromkeys(("goal", "audience", "constraint", "format", "source_named", "target")),
                "depends_on": None, "support_verdict": None,
            }]} for message in messages
        ]}))
