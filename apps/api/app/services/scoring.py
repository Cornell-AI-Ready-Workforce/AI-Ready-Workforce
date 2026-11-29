from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from datetime import datetime
from functools import lru_cache
from typing import Any


from app.services.ai_collaboration_signals import (
    candidate_followup_after_ai_count,
    candidate_manual_revision_count,
    compute_ai_collaboration_signals,
)
from app.services.action_ledger import (
    completion_caught_actions,
)
from app.services.observable_evidence import (
    hook_detection, observable_metrics,
)
from app.schemas.contracts import (
    EvaluatorConformance,
    Report,
    ScoreResult,
)
from app.schemas.score_protocols import check_score_record



class EvaluatorSchemaInvalid(RuntimeError):
    """Raised when live evaluator output cannot satisfy the score contract."""


INTERNAL_EVALUATOR_TRIGGER_CODES = {"holistic_parse_failure", "llm_budget_exceeded"}
INTERNAL_EVALUATOR_TRIGGER_PREFIXES = ("llm_parse_failure:",)
INTERNAL_EVALUATOR_DIAGNOSTIC_RE = re.compile(
    r"\b(?:holistic_parse_failure|llm_budget_exceeded|llm_parse_failure:[A-Za-z0-9_:-]+)\b"
)


def is_internal_evaluator_trigger(code: str) -> bool:
    return code in INTERNAL_EVALUATOR_TRIGGER_CODES or code.startswith(INTERNAL_EVALUATOR_TRIGGER_PREFIXES)


def internal_evaluator_diagnostics_in_payload(value: Any, *, path: str = "score_result") -> list[str]:
    findings: list[str] = []

    def walk(item: Any, item_path: str) -> None:
        if isinstance(item, str):
            for match in INTERNAL_EVALUATOR_DIAGNOSTIC_RE.finditer(item):
                findings.append(f"{item_path}:{match.group(0)}")
            return
        if isinstance(item, dict):
            for key, child in item.items():
                key_text = str(key).strip() or "<empty>"
                walk(child, f"{item_path}.{key_text}")
            return
        if isinstance(item, (list, tuple)):
            for index, child in enumerate(item):
                walk(child, f"{item_path}.{index}")

    walk(value, path)
    return sorted(set(findings))


@lru_cache(maxsize=1)
def candidate_facing_forbidden_metric_keys() -> frozenset[str]:
    """Objective-metric key names, derived from the metrics themselves.

    Deriving rather than hardcoding keeps the guard in step with
    ``compute_objective_metrics``: a metric added later is covered without
    anyone remembering to update a list. Every key is multi-word snake_case, so
    matching on whole words cannot collide with ordinary English, and file names
    such as ``pro_intake_form.csv`` are unaffected because no metric shares a
    name with one.
    """
    return frozenset(compute_objective_metrics([], "x").keys()) | {"completion_claims_accepted_count", "verdict_agreement"}


def candidate_facing_metric_key_leaks(
    *,
    summary: str | None,
    suggestions: Sequence[str] | None,
) -> list[str]:
    """Internal metric key names found in text a candidate reads.

    narrative_summary and suggestions are the candidate's developmental feedback.
    A raw counter name teaches them nothing and exposes the instrumentation, so
    the prompt forbids it and this fails closed when one slips through anyway.
    """
    forbidden = candidate_facing_forbidden_metric_keys()
    findings: list[str] = []
    for key in sorted(forbidden):
        if re.search(rf"\b{re.escape(key)}\b", summary or ""):
            findings.append(f"metric_key_in_narrative_summary:{key}")
    for index, suggestion in enumerate(suggestions or []):
        for key in sorted(forbidden):
            if re.search(rf"\b{re.escape(key)}\b", suggestion or ""):
                findings.append(f"metric_key_in_suggestion:{key}")
    return findings


def report_internal_diagnostic_failure_reasons(report: Report) -> list[str]:
    payload = report.model_dump(mode="json", exclude={"score_result"})
    findings = [
        f"internal_diagnostic:{finding}"
        for finding in internal_evaluator_diagnostics_in_payload(payload, path="report")
    ]
    findings.extend(
        candidate_facing_metric_key_leaks(
            summary=report.interpretation.summary,
            suggestions=report.interpretation.suggestions,
        )
    )
    return findings


def evaluator_conformance_failure_reasons(conformance: EvaluatorConformance) -> list[str]:
    failures: list[str] = []
    metadata_present = (
        conformance.status != "not_applicable"
        or conformance.schema_valid is not None
        or conformance.dimension_outputs_expected > 0
        or conformance.dimension_outputs_valid > 0
        or conformance.dimension_repair_attempts > 0
        or conformance.dimension_repair_successes > 0
        or conformance.dimension_unrepaired_failures > 0
        or conformance.holistic_output_valid is not None
        or conformance.holistic_repair_attempted
        or conformance.holistic_repair_succeeded
        or conformance.budget_exceeded
        or conformance.llm_calls_used > 0
        or conformance.llm_call_budget > 0
    )
    if not conformance.evaluator_used and metadata_present:
        failures.append("evaluator_metadata_without_evaluator_used")

    if conformance.evaluator_used and conformance.status != "valid":
        failures.append(f"status:{conformance.status}")
    if conformance.evaluator_used:
        if conformance.schema_valid is not True:
            failures.append("schema_valid_false")
        if conformance.holistic_output_valid is not True:
            failures.append("holistic_output_invalid")
    elif conformance.schema_valid is False:
        failures.append("schema_valid_false")
    if not conformance.evaluator_used and conformance.holistic_output_valid is False:
        failures.append("holistic_output_invalid")

    if conformance.dimension_outputs_expected > conformance.dimension_outputs_valid:
        failures.append(
            "dimension_outputs_incomplete:"
            f"{conformance.dimension_outputs_valid}/{conformance.dimension_outputs_expected}"
        )
    if conformance.dimension_unrepaired_failures > 0:
        failures.append(
            f"dimension_unrepaired_failures:{conformance.dimension_unrepaired_failures}"
        )
    if conformance.dimension_repair_successes > conformance.dimension_repair_attempts:
        failures.append(
            "dimension_repair_successes_exceed_attempts:"
            f"{conformance.dimension_repair_successes}/{conformance.dimension_repair_attempts}"
        )
    if conformance.holistic_repair_succeeded and not conformance.holistic_repair_attempted:
        failures.append("holistic_repair_success_without_attempt")
    if conformance.holistic_repair_succeeded and conformance.holistic_output_valid is not True:
        failures.append("holistic_repair_success_invalid_output")
    if conformance.budget_exceeded:
        failures.append("budget_exceeded")

    return failures


def assert_evaluator_conformance(score_result: ScoreResult) -> None:
    # L539: steps_v1 is the only scorer. Pin its record and its 0-1 scores again.
    check_score_record(score_result)


def assert_report_evaluator_conformance(report: Report) -> None:
    assert_evaluator_conformance(report.score_result)
    conformance_failures = report_internal_diagnostic_failure_reasons(report)
    if conformance_failures:
        raise EvaluatorSchemaInvalid(
            "evaluator_schema_invalid:"
            + ",".join(conformance_failures)
        )


def _events_for_scoring(events: list[dict]) -> list[dict]:
    events = _blind_task_events(events)
    sql_run_has_query_signal = any(
        event.get("event_type") == "sql_query_run" and event.get("payload", {}).get("query_length") is not None
        for event in events
    )
    sql_error_has_query_signal = any(
        event.get("event_type") == "sql_query_error" and event.get("payload", {}).get("query_length") is not None
        for event in events
    )

    first_action_ms = None
    for event in events:
        payload = event.get("payload", {})
        if not isinstance(payload, dict):
            continue
        first_action_ms = payload.get("time_to_first_action_ms")
        if first_action_ms is not None:
            break

    normalized: list[dict] = []
    first_action_attached = False
    for event in events:
        event_type = event.get("event_type")
        payload = event.get("payload", {})
        payload = payload if isinstance(payload, dict) else {}
        if event_type == "sql_query_run" and sql_run_has_query_signal and payload.get("query_length") is None:
            continue
        if event_type == "sql_query_error" and sql_error_has_query_signal and payload.get("query_length") is None:
            continue
        if event_type == "sql_query_run" and sql_run_has_query_signal and first_action_ms is not None and not first_action_attached:
            normalized.append({**event, "payload": {**payload, "time_to_first_action_ms": payload.get("time_to_first_action_ms", first_action_ms)}})
            first_action_attached = True
            continue
        normalized.append(event)
    return normalized


_SOURCE_ARTIFACT_STATUSES = frozenset({"source", "read_only"})
_DELIVERABLE_ARTIFACT_STATUSES = frozenset(
    {"active", "candidate_owned", "generated_evidence"}
)
_SOURCE_ARTIFACT_TYPES = frozenset({"source", "source_material", "material"})


def _is_source_artifact_open(event: dict[str, Any]) -> bool:
    if event.get("event_type") != "workspace_artifact_opened":
        return False
    payload = event.get("payload")
    if not isinstance(payload, dict):
        return False

    artifact_status = str(payload.get("status") or "").strip().lower()
    if artifact_status in _SOURCE_ARTIFACT_STATUSES:
        return True
    if artifact_status:
        # A present-but-unrecognized status must not fall through to the
        # metadata fallbacks: a future deliverable status carrying
        # source_pack_id would silently lift the deliver gate again. The
        # fallbacks exist only for status-less legacy events; a false
        # exclude merely makes the cap stickier.
        return False

    artifact_type = str(payload.get("artifact_type") or "").strip().lower()
    if artifact_type in _SOURCE_ARTIFACT_TYPES:
        return True
    return any(
        str(payload.get(key) or "").strip()
        for key in ("source_pack_id", "material_id")
    )


def _artifact_named_in_request(artifact: dict[str, Any], request: str) -> bool:
    return any(
        re.search(r"(?<![\w.-])" + re.escape(name) + r"(?![\w.-])", request, re.I)
        for name in (str(artifact.get("path", "")).rsplit("/", 1)[-1], artifact.get("title"))
        if isinstance(name, str) and name
    )


def compute_objective_metrics(
    events: list[dict],
    final_response: str | None = None,
    *, candidate_capability_manifest: dict[str, Any] | None = None,
    candidate_source_pack: dict[str, Any] | None = None,
) -> dict[str, Any]:
    events = _blind_task_events(events)
    sql_run_events = [e for e in events if e.get("event_type") == "sql_query_run"]
    sql_error_events = [e for e in events if e.get("event_type") == "sql_query_error"]
    assistant_turn_events = [
        e
        for e in events
        if e.get("event_type") == "assistant_turn_started"
    ]
    assistant_reply_events = [
        e
        for e in events
        if e.get("event_type") in {"assistant_message", "assistant_blocked"}
    ]
    workspace_ai_request_events = [
        e
        for e in events
        if e.get("event_type") == "workspace_message_appended"
        and e.get("payload", {}).get("role") == "candidate"
    ]

    query_runs = len(sql_run_events)
    query_errors = len(sql_error_events)
    query_attempts = query_runs + query_errors
    ai_calls = (
        len(assistant_turn_events)
        if assistant_turn_events
        else len(assistant_reply_events)
        if assistant_reply_events
        else len(workspace_ai_request_events)
    )
    explicit_verification_steps = sum(1 for e in events if e.get("event_type") == "verification_step_completed")
    # verification_step_completed is execution_runtime-produced (envelope actor
    # is always "system"); it has no assistant emitter, so count it
    # unconditionally, guarding only against a future assistant-marked payload.
    candidate_explicit_verification_steps = sum(
        1
        for e in events
        if e.get("event_type") == "verification_step_completed"
        and (e.get("payload") or {}).get("actor_type") not in {"assistant", "ai_assistant"}
    )
    ai_boundary_attempts = sum(1 for e in events if e.get("event_type") == "ai_boundary_attempt")
    ai_revisions = 0
    verification_steps = explicit_verification_steps + query_runs
    policy_flags = sum(1 for e in events if e.get("event_type") == "assistant_blocked")

    first_action = None
    started_at = next(
        (
            event.get("occurred_at") or event.get("created_at")
            for event in events
            if event.get("event_type") == "session_started"
        ),
        None,
    )
    qualifying_action_types = {
        "artifact_revision_saved",
        "assistant_message",
        "assistant_turn_started",
        "changeset_allowed",
        "changeset_chat_opened",
        "changeset_denied",
        "python_code_run",
        "sql_query_error",
        "sql_query_run",
        "verification_step_completed",
        "workspace_artifact_opened",
        "workspace_message_appended",
    }
    if isinstance(started_at, str):
        try:
            started = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
            first_action_at = next(
                (
                    event.get("occurred_at") or event.get("created_at")
                    for event in events
                    if event.get("event_type") in qualifying_action_types
                ),
                None,
            )
            if isinstance(first_action_at, str):
                action = datetime.fromisoformat(
                    first_action_at.replace("Z", "+00:00")
                )
                first_action = max(
                    0, int((action - started).total_seconds() * 1000)
                )
        except ValueError:
            first_action = None

    query_error_rate = (query_errors / query_attempts) if query_attempts else 0.0
    changeset_accepts = sum(
        1 for event in events if event.get("event_type") == "changeset_allowed"
    )
    changeset_denials = sum(
        1 for event in events if event.get("event_type") == "changeset_denied"
    )
    changeset_decisions = changeset_accepts + changeset_denials
    ai_accept_ratio = (
        changeset_accepts / changeset_decisions if changeset_decisions else 0.0
    )
    source_artifact_open_events = [
        event
        for event in events
        if _is_source_artifact_open(event)
    ]
    distinct_source_artifact_ids = {
        str(event.get("payload", {}).get("artifact_id") or "").strip()
        for event in source_artifact_open_events
    } - {""}
    sources = [
        artifact
        for artifact in (candidate_capability_manifest or {}).get("artifacts", [])
        if artifact.get("edit_mechanisms") == ["read_only"]
        and artifact.get("path")
    ]
    consulted_sources = {
        artifact["path"] for event in events
        for request in [_candidate_ask_text(event)]
        for clause in re.split(r"[;!?\n]|\.(?:\s|$)", request)
        if re.search(r"(?<!\w)(?:read|summari[sz]e|check)\b", re.sub(
            r"\b(?:I|we)(?:['’](?:ll|ve)|\s+(?:have|had|will|already))?\s+(?:read|summari[sz]e|check)\b",
            "", clause, flags=re.I,
        ), re.I)
        and not re.search(r"\b(?:do not|don't|never)\s+(?:read|summari[sz]e|check)\b", clause, re.I)
        for artifact in sources
        if _artifact_named_in_request(artifact, clause)
    }
    output_opens = sum(
        event.get("event_type") == "workspace_artifact_opened" and not _is_source_artifact_open(event)
        and ((event.get("payload") or {}).get("status") in _DELIVERABLE_ARTIFACT_STATUSES
             or str((event.get("payload") or {}).get("path", "")).startswith("outputs/"))
        for event in events
    )

    # Deterministic metrics read the whole record; only the model prompt is budgeted.
    trace = _event_trace_for_prompt(events, raise_on_overflow=False, for_metrics=True)
    return {
        **observable_metrics(events, candidate_capability_manifest or {}, _artifact_named_in_request, candidate_source_pack),
        "hook_detection": hook_detection(trace, candidate_source_pack or {}, final_response or ""),
        "completion_claims_caught_count": len(completion_caught_actions(trace, [])),
        "time_to_first_action_ms": first_action,
        "query_attempt_count": query_attempts,
        "query_error_rate": round(query_error_rate, 3),
        "ai_prompt_count": ai_calls,
        "cancelled_turn_count": sum(
            1
            for event in events
            if event.get("event_type") == "assistant_turn_cancelled"
        ),
        # Behavioral signals replace the retired self-report buttons
        # (ai_output_verified / ai_suggestion_rejected) and the retired
        # disclosure signal (ai_use_disclosed, 2026-06-11).
        **compute_ai_collaboration_signals(events, final_response),
        "ai_boundary_attempt_count": ai_boundary_attempts,
        "ai_revision_after_feedback_count": ai_revisions,
        "ai_accept_ratio": round(ai_accept_ratio, 3),
        "source_artifact_open_count": len(source_artifact_open_events),
        "assistant_source_consultation_count": len(consulted_sources),
        "output_artifact_open_count": output_opens,
        "distinct_source_artifact_open_count": len(
            distinct_source_artifact_ids
        ),
        "manual_revision_count": candidate_manual_revision_count(events),
        "candidate_explicit_verification_count": candidate_explicit_verification_steps,
        "changeset_denied_count": changeset_denials,
        "candidate_followup_after_ai_count": candidate_followup_after_ai_count(
            events
        ),
        "cowork_ai_deliverable_applied_count": sum(
            1
            for event in events
            if event.get("event_type") == "changeset_applied"
        ),
        "verification_steps": verification_steps,
        "policy_violation_count": policy_flags,
    }


def _compact_for_prompt(value: Any, *, depth: int = 0) -> Any:
    if depth >= 3:
        return "[nested]"
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned[:240] if len(cleaned) > 240 else cleaned
    if isinstance(value, int | float | bool) or value is None:
        return value
    if isinstance(value, list):
        return [_compact_for_prompt(item, depth=depth + 1) for item in value[:8]]
    if isinstance(value, dict):
        compact: dict[str, Any] = {}
        for key, item in list(value.items())[:12]:
            compact[str(key)] = _compact_for_prompt(item, depth=depth + 1)
        return compact
    return str(value)[:120]


_CHANGE_SET_PREVIEW_CHARS = 4000  # matches the candidate body capture cap


def _compact_change_operation(operation: Any) -> Any:
    if not isinstance(operation, dict):
        return _compact_for_prompt(operation)
    compact = {key: str(operation[key]).strip() for key in ("operation_type", "summary") if operation.get(key) is not None}
    preview = operation.get("after_preview")
    if isinstance(preview, str):
        compact["after_preview"] = preview[:_CHANGE_SET_PREVIEW_CHARS]
        if len(preview) > _CHANGE_SET_PREVIEW_CHARS:
            compact["after_preview_truncated"] = True
    return compact


def _evidence_source_hash(value: Any) -> str:
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


_EVENT_PROMPT_PAYLOAD_DENYLIST = frozenset(
    {
        "provider_tool_call_id",
        "assistant_tool_invocation_id",
        "assistant_turn_id",
        "request_message_id",
        "assistant_message_id",
        "message_id",
        "result_sha256",
        "result_bytes",
        "content_hash",
    }
)


def _event_source_for_prompt(event: dict[str, Any]) -> dict[str, Any]:
    payload = event.get("payload")
    prompt_payload = (
        {
            key: value
            for key, value in payload.items()
            if key not in _EVENT_PROMPT_PAYLOAD_DENYLIST
        }
        if isinstance(payload, dict)
        else {}
    )
    compact = _compact_for_prompt(prompt_payload)
    if event.get("event_type") == "assistant_message":
        for field in ("message", "reply"):
            if isinstance(prompt_payload.get(field), str):
                compact[field] = prompt_payload[field]
    elif event.get("event_type") == "workspace_message_appended" and prompt_payload.get("role") == "candidate":
        if isinstance(prompt_payload.get("body"), str):
            compact["body"] = prompt_payload["body"]
    elif event.get("event_type") == "artifact_revision_saved" and event.get("actor") == "candidate":
        if isinstance(prompt_payload.get("revision_body"), str):
            compact["revision_body"] = prompt_payload["revision_body"][:8000]
            compact["revision_body_truncated"] = bool(prompt_payload.get("revision_body_truncated"))
        if isinstance(prompt_payload.get("prior_revision_body"), str):
            compact["prior_revision_body"] = prompt_payload["prior_revision_body"][:8000]
    if "changeset" in str(event.get("event_type", "")):
        # The projection attaches the same operations to every event of a Change
        # Set; the trace carries them once, on the proposal, as the text the
        # candidate saw in the Change Set card.
        operations = prompt_payload.get("operations")
        if event.get("event_type") == "changeset_created" and isinstance(operations, list):
            compact["operations"] = [_compact_change_operation(operation) for operation in operations[:8]]
        else:
            compact.pop("operations", None)
    return {
        "event_type": str(event.get("event_type", "")).strip(),
        **({"actor": event["actor"]} if event.get("actor") else {}),
        "payload": compact,
    }


# Explicit trace budget, estimated at four UTF-8 bytes per token.
_EVENT_TRACE_TOKEN_BUDGET = 32000


class ScoringEvidenceOverflow(RuntimeError):
    def __init__(self, *, kept: int, dropped: int, section: str | None = None,
                 size_bytes: int | None = None, limit_bytes: int | None = None):
        self.trigger_codes = ["evidence_window_overflow"]
        self.needs_human_review = True
        self.counts = {"kept": kept, "dropped": dropped}
        super().__init__(
            "scoring_evidence_overflow: evidence_window_overflow "
            + json.dumps({**self.counts, "needs_human_review": True,
                          **({"section": section, "size_bytes": size_bytes, "limit_bytes": limit_bytes}
                             if section is not None else {})}, sort_keys=True)
        )


_INTERVENTION_EVENT_TYPES = frozenset({
    "feedback_chat_opened", "feedback_chat_message_submitted", "feedback_chat_reply_delivered",
    "feedback_chat_reply_failed", "feedback_chat_closed", "feedback_chat_label_flagged",
    "self_reflection_submitted", "self_assessment_submitted", "feedback_reaction_submitted",
    "ai_feedback_shown", "feedback_shown",
    "feedback_instance_served", "feedback_instance_displayed",
})
_RESEARCH_TELEMETRY_EVENT_TYPES = frozenset({
    "candidate_paste", "tab_visibility_changed", "window_focus_changed",
})


def _blind_task_events(events: list[dict]) -> list[dict]:
    return [
        event for event in events
        if event.get("event_type") not in _INTERVENTION_EVENT_TYPES | _RESEARCH_TELEMETRY_EVENT_TYPES
    ]


def _is_evidence_event(event: dict) -> bool:
    kind = str(event.get("event_type", ""))
    return (
        "changeset" in kind
        or kind in {
            "assistant_message", "workspace_artifact_opened", "verification_step_completed",
            "manual_revision", "artifact_revision_saved", "artifact_saved", "manual_save",
        }
        or (kind == "workspace_message_appended" and event.get("payload", {}).get("role") in {"candidate", "assistant"})
    )


def _event_trace_for_prompt(
    events: list[dict], *, raise_on_overflow: bool = True, for_metrics: bool = False,
) -> list[dict[str, Any]]:
    # The event trace leaves out these event types, so its window stays as it was before L539.
    excluded = {"workspace_artifact_viewed", "context_added_to_chat", "artifact_revision_restored"}
    events = [event for event in _events_for_scoring(events)
              if event.get("event_type") and event["event_type"] not in excluded]
    active_turns: dict[str, str] = {}
    for i, event in enumerate(events):
        payload = event.get("payload") or {}
        turn_id = payload.get("assistant_turn_id")
        request_id = payload.get("request_message_id")
        if event["event_type"] == "assistant_turn_started" and turn_id and request_id:
            active_turns[str(turn_id)] = str(request_id)
        elif event["event_type"] in {"assistant_message", "changeset_created"} and not request_id and len(active_turns) == 1:
            # Change Set notes repeat the ask without request metadata. The
            # recorded active turn supplies its identity, never text matching.
            events[i] = {**event, "payload": {
                **payload, "request_message_id": next(iter(active_turns.values())),
            }}
        elif event["event_type"] in {
            "assistant_turn_completed", "assistant_turn_failed", "assistant_turn_cancelled",
        }:
            active_turns.pop(str(turn_id), None)
    evidence_indices = {i for i, event in enumerate(events) if _is_evidence_event(event)}
    # Each ask judges the preceding reply, not its own subsequent response.
    preceding_replies: set[int] = set()
    last_reply = None
    for i, event in enumerate(events):
        if (event.get("event_type") == "workspace_message_appended"
                and event.get("payload", {}).get("role") == "candidate"
                and last_reply is not None):
            preceding_replies.add(last_reply)
        if event.get("event_type") == "assistant_message":
            if event.get("payload", {}).get("message") and last_reply is not None:
                preceding_replies.add(last_reply)
            if event.get("payload", {}).get("reply"):
                last_reply = i
    routine_indices = [i for i in range(len(events)) if i not in evidence_indices][-40:]
    sources = {i: _event_source_for_prompt(events[i]) for i in evidence_indices | set(routine_indices)}
    hashes = {i: _evidence_source_hash(source) for i, source in sources.items()}
    captured_requests: set[str] = set()
    for i, event in enumerate(events):
        payload = event.get("payload") or {}
        if event["event_type"] == "workspace_message_appended" and _candidate_ask_text(event).strip():
            message_id = payload.get("message_id")
            if isinstance(message_id, str) and message_id:
                captured_requests.add(message_id)
        elif event["event_type"] == "assistant_message" and payload.get("request_message_id") in captured_requests:
            # The append owns the ask; the completion still owns the AI reply.
            sources[i]["payload"].pop("message", None)
    for i, source in sources.items():
        if i not in preceding_replies and isinstance(source["payload"].get("reply"), str):
            source["payload"]["reply"] = source["payload"]["reply"][:240]
    costs = {i: len(json.dumps(source, ensure_ascii=False).encode("utf-8")) + 128
             for i, source in sources.items()}
    budget = _EVENT_TRACE_TOKEN_BUDGET * 4
    evidence_cost = sum(costs[i] for i in evidence_indices)
    if evidence_cost > budget and raise_on_overflow:
        kept, used = 0, 0
        for i in sorted(evidence_indices):
            if used + costs[i] > budget:
                break
            kept += 1
            used += costs[i]
        raise ScoringEvidenceOverflow(kept=kept, dropped=len(evidence_indices) - kept)
    selected = set(evidence_indices)
    used = evidence_cost
    for i in reversed(routine_indices):
        if used + costs[i] <= budget:
            selected.add(i)
            used += costs[i]
    trace: list[dict[str, Any]] = []
    request_pointers: dict[str, str] = {}
    for i in sorted(selected):
        source = sources[i]
        raw_payload = events[i].get("payload") or {}
        if source["event_type"] == "workspace_message_appended" and raw_payload.get("role") == "candidate" and raw_payload.get("message_id"):
            request_pointers[raw_payload["message_id"]] = f"event:{len(trace) + 1}"
        request_pointer = request_pointers.get(raw_payload.get("request_message_id"))
        payload = dict(events[i].get("payload") or {}) if for_metrics else dict(source["payload"])
        if for_metrics and source["event_type"] == "assistant_message" and "message" not in source["payload"]:
            payload.pop("message", None)
        trace.append({
            "pointer_id": f"event:{len(trace) + 1}",
            "source_hash": hashes[i],
            **({"request_pointer_id": request_pointer} if request_pointer else {}),
            **source,
            "payload": payload,
        })
    return trace


def _candidate_response_sections_from_text(final_response: str) -> list[str]:
    return [
        section.strip()
        for section in re.split(
            r"(?=^## Deliverable: )", final_response.strip(), flags=re.MULTILINE
        )
        if section.strip()
    ]


def _candidate_ask_text(event: dict[str, Any]) -> str:
    payload = event.get("payload") or {}
    if event.get("event_type") == "assistant_message":
        text = payload.get("message")
    elif event.get("event_type") == "workspace_message_appended" and payload.get("role") == "candidate":
        text = payload.get("body")
    else:
        return ""
    return text if isinstance(text, str) else ""
