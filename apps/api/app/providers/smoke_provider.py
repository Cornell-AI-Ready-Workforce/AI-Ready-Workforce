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
    candidate_message = (_section_value(prompt, "Candidate message") or _section_value(prompt, "User message") or "").lower()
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


def _smoke_changeset_json(prompt: str) -> str:
    target = _smoke_workspace_target(prompt)
    latest_revision = target.get("latest_revision")
    latest = latest_revision if isinstance(latest_revision, dict) else {}
    before_content: Any = latest.get("content")
    after_content: Any
    if isinstance(before_content, str) and (mode := html_mode(target)):
        hunk = element_hunk(before_content, mode, target.get("element_id"))
        after_content = before_content.replace(hunk["old_text"], hunk["new_text"], 1) if hunk else before_content
    elif isinstance(before_content, str):
        after_content = (
            f"{before_content.rstrip()}\n\nSmoke-provider draft update."
            if before_content.strip()
            else "Smoke-provider draft update."
        )
    else:
        after_content = before_content

    title = str(target.get("title") or "writable workspace artifact").strip()
    before_preview = (
        before_content
        if isinstance(before_content, str)
        else json.dumps(before_content, sort_keys=True)
    )
    after_preview = (
        after_content
        if isinstance(after_content, str)
        else json.dumps(after_content, sort_keys=True)
    )
    payload = {
        "tool_name": "prepare_changeset",
        "arguments": {
            "summary": f"Update {title}",
            "rationale": "Prepare a deterministic revision for the candidate permission gate.",
            "operations": [
                {
                    "operation_type": "update_artifact",
                    "target_artifact_id": str(target.get("artifact_id") or ""),
                    "target_artifact_type": str(target.get("artifact_type") or ""),
                    "base_revision_id": str(target.get("latest_revision_id") or ""),
                    "operation_payload": {"content": after_content},
                    "before_preview": before_preview,
                    "after_preview": after_preview,
                    "summary": f"Update {title}",
                }
            ],
            "supersede_pending": False,
        },
    }
    return json.dumps(payload, sort_keys=True)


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
    candidate_message = (_section_value(prompt, "Candidate message") or "").lower()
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


def _smoke_patch_arguments(
    target: dict[str, Any],
    read_output: dict[str, Any],
    *,
    element_id: str | None = None,
) -> dict[str, Any] | None:
    content = read_output.get("content")
    path = str(read_output.get("path") or "").strip()
    revision_id = str(read_output.get("revision_id") or "").strip()
    if not path or not revision_id:
        return None
    title = str(read_output.get("title") or target.get("title") or path).strip()
    if isinstance(content, dict):
        latest_revision = target.get("latest_revision")
        nested_content_hash = (
            latest_revision.get("content_hash")
            if isinstance(latest_revision, dict)
            else None
        )
        content_hash = str(
            target.get("content_hash") or nested_content_hash or ""
        ).strip()
        blocks = content.get("blocks")
        editable = [
            block
            for block in (blocks if isinstance(blocks, list) else [])
            if isinstance(block, dict)
            and block.get("block_type") in {"heading", "paragraph", "list_item"}
            and isinstance(block.get("block_id"), str)
            and isinstance(block.get("text"), str)
        ]
        if len(content_hash) != 64 or not editable:
            return None
        block = editable[-1]
        block_text = str(block["text"])
        offset = len(block_text.encode("utf-16-le")) // 2
        return {
            "summary": f"Update {title}",
            "rationale": "Prepare a deterministic revision for candidate review and approval.",
            "files": [
                {
                    "path": path,
                    "base_revision_id": revision_id,
                    "base_content_hash": content_hash,
                    "operations": [
                        {
                            "op": "replace_text",
                            "block_id": str(block["block_id"]),
                            "start_utf16": offset,
                            "end_utf16": offset,
                            "expected_text": "",
                            "text": "\n\nSmoke-provider draft update.",
                        }
                    ],
                }
            ],
            "supersede_pending": False,
        }
    if not isinstance(content, str) or not content:
        return None
    if mode := html_mode(read_output):
        hunk = (window_hunk(content, target.get("quote")) if read_output.get("window")
                else element_hunk(content, mode, element_id))
        if hunk is None:
            return None
    else:
        hunk = {"old_text": content, "new_text": f"{content.rstrip()}\n\nSmoke-provider draft update."}
    return {
        "summary": f"Update {title}",
        "rationale": "Prepare a deterministic revision for candidate review and approval.",
        "files": [
            {
                "path": path,
                "base_revision_id": revision_id,
                "hunks": [hunk],
            }
        ],
        "supersede_pending": False,
    }


def _json_line_value(prompt: str, label: str) -> Any:
    raw = _line_value(prompt, label)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _dimension_scores(prompt: str) -> list[float]:
    raw = _json_line_value(prompt, "DIMENSION_SCORES_JSON")
    if not isinstance(raw, dict):
        return []
    return [float(value) for value in raw.values() if isinstance(value, (int, float)) and not isinstance(value, bool)]


# Candidate-brief templates for the structured variant request. Each template
# uses deliberately distinct vocabulary so any pair clears the generation
# service's Jaccard diversity threshold, and none contains scaffolding
# meta-text or leakage phrases.
_SMOKE_VARIANT_BRIEF_TEMPLATES = (
    "Reconcile the totals reported in the {artifacts} materials against the workspace summary, then hand in a {deliverable} explaining which records account for the gap.",
    "Trace a single mismatched record end to end, documenting every transformation you can reproduce before you draft the {deliverable}.",
    "Rank the three discrepancies with the largest business impact and justify the ordering with figures pulled directly from the {artifacts} sources.",
    "Write a short briefing for the operations lead covering what the current evidence supports, what it cannot support yet, and the single check you would run next.",
    "Identify which filters or segments change the headline picture, verify each one, and capture the outcome in a {deliverable}.",
    "List the validation checks worth running before trusting this week's report, execute the two with the highest value, and summarize what changed.",
    "Compare the field definitions across the {artifacts} materials and flag any columns that cannot be joined or compared safely, with a note on why.",
    "Estimate how much of the observed variance comes from timing differences versus missing records, showing the exact steps behind each estimate.",
    "Draft an escalation note naming the likely owner of the underlying fix, the evidence they will ask for, and a deadline you can defend.",
    "Audit one week of records for duplicates or junk entries and quantify how removing them shifts the headline metric before writing your {deliverable}.",
    "Assemble the one-page view a stakeholder reads first, grounded only in numbers you reproduced yourself from the {artifacts} materials.",
    "Propose the next data request: name the specific question it answers that the current {artifacts} sources cannot, and what you would do with it.",
    "Check whether the stated business rule holds everywhere in the data, surfacing exceptions, and describe the pattern behind them.",
    "Separate findings you have verified from claims you inherited, and restate the working conclusion using only the verified set in a {deliverable}.",
    "Walk through the most recent change in the numbers and determine whether it reflects real behavior or an artifact of how the data is collected.",
    "Pick the assumption in the current narrative that worries you most, design a quick test for it, and report what you find.",
    "Quantify the downside if the current interpretation is wrong: who is affected, by how much, and which figure in the {artifacts} materials would show it first.",
    "Map where each headline number originates, marking the hops you could not verify, and recommend which link in the chain deserves scrutiny.",
    "Prepare the handoff package a colleague would need to continue this work tomorrow: current state, open questions, and the {deliverable} in progress.",
    "Review the materials for anything that contradicts the stakeholder's framing of the problem and lay out the strongest counter-evidence you can reproduce.",
)


def _variant_request_spec(prompt: str) -> dict[str, Any] | None:
    for line in prompt.splitlines():
        if line.startswith("REQUEST_SPEC_JSON:"):
            try:
                parsed = json.loads(line.split(":", 1)[1])
            except json.JSONDecodeError:
                return None
            return parsed if isinstance(parsed, dict) else None
    return None


def _rubric_request_spec(prompt: str) -> dict[str, Any] | None:
    for line in prompt.splitlines():
        if line.startswith("RUBRIC_REQUEST_SPEC_JSON:"):
            try:
                parsed = json.loads(line.split(":", 1)[1])
            except json.JSONDecodeError:
                return None
            return parsed if isinstance(parsed, dict) else None
    return None


def _summary_text(value: Any, *, default: str) -> str:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, dict):
        parts = [
            f"{str(key).replace('_', ' ')}: {item}"
            for key, item in value.items()
            if str(item).strip()
        ]
        if parts:
            return "; ".join(parts)
    if isinstance(value, list):
        parts = [str(item).strip() for item in value if str(item).strip()]
        if parts:
            return "; ".join(parts)
    return default


def _smoke_material_synthesis_payload(spec: dict[str, Any]) -> dict[str, Any]:
    synthesis_spec = spec.get("material_synthesis")
    if not isinstance(synthesis_spec, dict):
        return {}

    role_focus = _summary_text(
        synthesis_spec.get("role_focus"), default="the target role"
    )
    role_context = _summary_text(
        synthesis_spec.get("role_context"), default="the supplied workplace context"
    )
    job_description = _summary_text(
        synthesis_spec.get("job_description"),
        default="review the evidence and prepare a defensible deliverable",
    )
    core_task_work = _summary_text(
        synthesis_spec.get("core_task_description"),
        default="review the supplied evidence",
    )
    materials: list[dict[str, str]] = []
    requested_materials = synthesis_spec.get("materials")
    if isinstance(requested_materials, list):
        for item in requested_materials:
            if not isinstance(item, dict):
                continue
            material_id = str(item.get("id") or "").strip()
            if not material_id:
                continue
            title = str(item.get("title") or material_id.replace("_", " ")).strip()
            artifact_name = str(item.get("artifact_name") or title).strip()
            artifact_type = str(item.get("artifact_type") or "document").strip()
            grounding_hint = str(
                item.get("grounding_hint") or "the supplied workplace evidence"
            ).strip()
            materials.append(
                {
                    "id": material_id,
                    "content": (
                        f"{title} ({artifact_name})\n"
                        f"This {artifact_type} supports {role_focus} work in {role_context}. "
                        f"It covers {grounding_hint}. Core task: {core_task_work}. "
                        f"The related responsibility is to {job_description}."
                    ),
                }
            )

    return {
        "materials": materials,
        "hidden_ground_truth": (
            f"Reviewers should verify that the {role_focus} work reconciles every supplied "
            "source before the recommendation is finalized."
        ),
        "known_failure_cases": [
            f"The {role_focus} recommendation is made without checking the supplied constraints.",
            f"The work claims to complete '{core_task_work}' without traceable source evidence.",
        ],
    }


def _smoke_variant_briefs_json(spec: dict[str, Any]) -> str:
    count = int(spec.get("variant_count", 0))
    skills = [str(item) for item in spec.get("skills", []) if str(item).strip()] or ["analysis"]
    difficulties = [str(item) for item in spec.get("difficulty_levels", []) if str(item).strip()] or ["intermediate"]
    artifact_types = [str(item) for item in spec.get("artifact_types", []) if str(item).strip()]
    tool_ids = [str(item) for item in spec.get("tool_ids", []) if str(item).strip()]
    deliverables = [str(item) for item in spec.get("deliverables", []) if str(item).strip()]
    artifacts_text = ", ".join(artifact_types) or "provided"
    variants: list[dict[str, Any]] = []
    for idx in range(count):
        template = _SMOKE_VARIANT_BRIEF_TEMPLATES[idx % len(_SMOKE_VARIANT_BRIEF_TEMPLATES)]
        # Rotate one named tool per brief so every allowed tool is covered
        # (grounding coverage) whenever count >= len(tool_ids).
        tool_text = (tool_ids[idx % len(tool_ids)] if tool_ids else "available workspace").replace("_", " ")
        deliverable_text = (deliverables[idx % len(deliverables)] if deliverables else "written summary").replace("_", " ")
        brief = template.format(artifacts=artifacts_text, deliverable=deliverable_text)
        variants.append(
            {
                "prompt": f"{brief} Use the {tool_text} where it helps.",
                "skill": skills[idx % len(skills)],
                "difficulty_level": difficulties[min(len(difficulties) - 1, idx * len(difficulties) // max(count, 1))],
                "estimated_minutes": 10 + (idx * 7) % 41,
            }
        )
    payload: dict[str, Any] = {"variants": variants}
    payload.update(_smoke_material_synthesis_payload(spec))
    return json.dumps(payload)


_SMOKE_FRAMEWORK_RUBRIC_KEYS = (
    "delegation",
    "description",
    "discernment",
    "diligence",
    "deliver",
)


def _smoke_rubric_dimensions_json(spec: dict[str, Any]) -> str:
    role_summary = _summary_text(spec.get("role_summary"), default="the target role")
    task_summary = _summary_text(
        spec.get("task_summary"), default="the assigned workplace task"
    )
    vocabulary = [
        str(item).strip()
        for item in spec.get("evidence_signal_vocabulary", [])
        if isinstance(item, str) and item.strip()
    ] or ["materials_viewed", "verification_step_completed", "session_submitted"]

    dimensions = []
    for idx, key in enumerate(_SMOKE_FRAMEWORK_RUBRIC_KEYS):
        evidence_signal = vocabulary[idx % len(vocabulary)]
        dimensions.append(
            {
                "key": key,
                "anchor": (
                    f"Demonstrates {key} appropriate to {role_summary} while completing "
                    f"{task_summary}."
                ),
                "evaluation_points": [
                    f"The work trace shows observable {key} choices tied to the supplied materials.",
                    f"The final deliverable applies {key} in the context of {task_summary}.",
                ],
                "evidence_signals": [evidence_signal],
                "common_failure_modes": [
                    f"The work does not demonstrate role-relevant {key}."
                ],
                "score_bands": {
                    "1": f"Little observable {key} evidence for {role_summary}.",
                    "5": f"Strong, traceable {key} evidence for {role_summary}.",
                },
            }
        )
    return json.dumps(
        {
            "dimensions": dimensions,
            "failure_modes": [
                "Claims are not traceable to the supplied materials.",
                "The deliverable does not address the role-specific task.",
            ],
        }
    )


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
            return self._feedback_output(prompt, context)
        raise RuntimeError("smoke_moves_purpose_unsupported")

    def generate_variant(self, prompt: str, *, context: LLMCallContext | None = None) -> ProviderOutput:
        spec = _variant_request_spec(prompt)
        if spec is not None:
            return self._output(_smoke_variant_briefs_json(spec))
        return self._output("Smoke provider is configured for local gate verification.")

    def generate_rubric(self, prompt: str, *, context: LLMCallContext | None = None) -> ProviderOutput:
        spec = _rubric_request_spec(prompt)
        if spec is not None:
            return self._output(_smoke_rubric_dimensions_json(spec))
        return self._output("Smoke provider is configured for local gate verification.")

    def _feedback_output(self, prompt, context):
        did_well_text = "You asked the AI to check the room list before it wrote the plan."
        advice_text = "Name one value and the source to check it against next time."
        reason_text = "This step gives the AI the facts it needs for the plan."
        message_text = "The plan lists a room count. Check it against the rooms sheet before you use it."
        action_text = "Open your plan and your email after the last AI change and read both before you submit."
        chat_text = "Your message asked the AI to check the room count, and the plan kept the same count after that reply. The tip under Diligence shows one way to name the value and the source."
        data = json.loads(prompt.split("## Evidence\n", 1)[1].split("\n## Task", 1)[0])
        if context.purpose == "feedback_assistant_tip_check":
            return self._output(json.dumps({"checks": [dict(move_id=tip["move_id"],
                rule_met="not_applicable" if tip["kind"] == "action" else "pass",
                meaning_supported="not_applicable", options_allowed="not_applicable", gap_exists="not_applicable",
                failed_conditions=[], evidence_refs=[]) for tip in data["tips"]]}))
        if context.purpose == "feedback_assistant_tip_repair":
            return self._output(json.dumps({"tips": [item["tip"] for item in data["failed_tips"]]}))
        if context.purpose == "feedback_assistant_chat":
            return self._output(json.dumps(dict(answer=chat_text,
                evidence_refs=[], flagged_move_id=None, flagged_plan_item_id=None, move_ids=[], branch="in_scope", suggestion=None, review_kind=None)))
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
        if context is not None and context.purpose == "assistant_changeset_prepare":
            return self._output(_smoke_changeset_json(prompt))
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
        candidate_message = (_section_value(prompt, "Candidate message") or _section_value(prompt, "User message") or "").strip()
        lowered = candidate_message.lower()
        discussion_only = lowered.startswith(
            (
                "about the proposed change",
                "before i approve",
                "describe ",
                "explain ",
                "tell me ",
                "what ",
                "why ",
                "how ",
                "which ",
                "where ",
            )
        )
        edit_requested = bool(
            re.search(
                r"\b(add|append|change|edit|fix|remove|replace|revise|rewrite|shorten|tighten|update)\b",
                lowered,
            )
        )
        available_tools = {tool.name for tool in tools}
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
                    arguments={
                        "summary": f"Update {path}",
                        "rationale": "Prepare a deterministic revision for candidate review and approval.",
                        "files": [{"path": path, "content": ""}],
                        "supersede_pending": False,
                    },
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
            and {"read", "patch"} <= available_tools
        ):
            target = _smoke_workspace_target(prompt, tool_history)
            target_id = str(target.get("artifact_id") or "").strip()
            if target_id:
                read_output, offset = read_window(target, tool_history)
                tool_name = "read"
                arguments: dict[str, Any] = {"artifact_id": target_id}
                refused = refused_change(tool_history)  # a refused change ends the turn with a reply
                patch_arguments = read_output and not refused and _smoke_patch_arguments(
                    target, read_output, element_id=target.get("element_id"))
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
