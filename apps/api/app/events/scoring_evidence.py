"""Fail-closed projection from the session stream to scoreable evidence."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.events.envelope import SCHEMA_VERSION, TrustClass


SCORING_EVIDENCE_PROJECTION_VERSION = "1.0"


@dataclass(frozen=True)
class ScoringEvidenceRule:
    producer_actors: frozenset[tuple[str, str]]


def _pairs(*items: tuple[str, str]) -> ScoringEvidenceRule:
    return ScoringEvidenceRule(producer_actors=frozenset(items))


_SYSTEM_LIFECYCLE = _pairs(("session_lifecycle", "system"))
_ASSISTANT = _pairs(("assistant", "assistant"))
_ASSISTANT_TOOLS = _pairs(("assistant_tools", "assistant"))
_ASSISTANT_CHANGESET = _pairs(("assistant_changeset", "assistant"))
_CANDIDATE_WORKSPACE = _pairs(("candidate_workspace", "candidate"))
_CANDIDATE_WORKSPACE_SYSTEM = _pairs(
    ("candidate_workspace_system", "system")
)
_EXECUTION_RUNTIME = _pairs(("execution_runtime", "system"))


# Scoring eligibility is explicit and versioned. Producer trust by itself never
# opts a new event type into scoring.
SCORING_EVIDENCE_RULES: dict[str, ScoringEvidenceRule] = {
    "session_started": _SYSTEM_LIFECYCLE,
    "session_submitted": _SYSTEM_LIFECYCLE,
    "final_response_captured": _SYSTEM_LIFECYCLE,
    "defense_session_created": _SYSTEM_LIFECYCLE,
    "deliverable_submitted": _pairs(("deliverables", "candidate")),
    "oral_response_uploaded": _pairs(("oral_responses", "candidate")),
    "oral_response_transcribed": _pairs(("oral_responses", "candidate")),
    "oral_response_transcription_failed": _pairs(
        ("oral_responses", "candidate")
    ),
    "oral_response_seeded": _pairs(("scorer", "scorer")),
    "assistant_message": _ASSISTANT,
    "assistant_blocked": _ASSISTANT,
    "ai_boundary_attempt": _ASSISTANT,
    "workspace_message_appended": _pairs(
        ("assistant", "assistant"),
        ("candidate_workspace", "candidate"),
        ("candidate_workspace_system", "system"),
    ),
    "assistant_turn_started": _ASSISTANT,
    "assistant_turn_cancelled": _ASSISTANT,
    "assistant_turn_completed": _ASSISTANT,
    "assistant_turn_failed": _pairs(
        ("assistant", "assistant"),
        ("assistant_changeset", "assistant"),
    ),
    "assistant_turn_retry_requested": _ASSISTANT,
    "assistant_context_read": _ASSISTANT_TOOLS,
    "assistant_output_staged": _pairs(
        ("assistant", "assistant"),
        ("assistant_tools", "assistant"),
    ),
    "assistant_changeset_prepared": _ASSISTANT_TOOLS,
    "assistant_changeset_prepare_requested": _ASSISTANT_CHANGESET,
    "assistant_changeset_prepare_completed": _ASSISTANT_CHANGESET,
    "assistant_changeset_prepare_failed": _ASSISTANT_CHANGESET,
    "assistant_workspace_tool_completed": _pairs(
        ("assistant", "assistant"),
        ("assistant_changeset", "assistant"),
    ),
    "assistant_workspace_tool_failed": _pairs(
        ("assistant", "assistant"),
        ("assistant_changeset", "assistant"),
    ),
    "changeset_created": _pairs(
        ("assistant_changeset", "assistant"),
        ("candidate_workspace", "candidate"),
    ),
    "changeset_superseded": _pairs(
        ("assistant_changeset", "assistant"),
        ("candidate_workspace", "candidate"),
    ),
    "changeset_chat_opened": _CANDIDATE_WORKSPACE,
    "changeset_allowed": _CANDIDATE_WORKSPACE,
    "changeset_denied": _CANDIDATE_WORKSPACE,
    "changeset_applied": _CANDIDATE_WORKSPACE_SYSTEM,
    "changeset_apply_failed": _CANDIDATE_WORKSPACE_SYSTEM,
    "changeset_staled": _CANDIDATE_WORKSPACE_SYSTEM,
    "artifact_revision_saved": _CANDIDATE_WORKSPACE,
    "artifact_save_conflicted": _CANDIDATE_WORKSPACE,
    "workspace_artifact_opened": _CANDIDATE_WORKSPACE,
    "workspace_artifact_viewed": _CANDIDATE_WORKSPACE,
    "context_added_to_chat": _CANDIDATE_WORKSPACE,
    "artifact_revision_restored": _CANDIDATE_WORKSPACE,
    "sql_query_run": _EXECUTION_RUNTIME,
    "sql_query_error": _EXECUTION_RUNTIME,
    "python_code_run": _EXECUTION_RUNTIME,
    "verification_step_completed": _EXECUTION_RUNTIME,
}


_UNOWNED_SCORING_FIELDS = frozenset(
    {
        "accept_ratio",
        "policy_violation",
        "time_to_first_action_ms",
    }
)


def _payload_is_valid(event_type: str, payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    # R0 removes browser-era aliases instead of allowing a trusted but unrelated
    # event to smuggle their old metric fields into objective scoring.
    if _UNOWNED_SCORING_FIELDS.intersection(payload):
        return False
    if event_type == "assistant_message" and payload.get("allowed") is not True:
        return False
    if event_type == "session_started":
        return payload == {"source": "preflight_accepted"} or payload.get(
            "source"
        ) == "attempt_1_inheritance"
    return True


def scoring_evidence_projection(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return only evidence valid for the pinned scoring projection version."""

    projected: list[dict[str, Any]] = []
    for event in events:
        if not isinstance(event, dict):
            continue
        event_type = event.get("event_type")
        rule = SCORING_EVIDENCE_RULES.get(event_type)
        if rule is None:
            continue
        if event.get("schema_version") != SCHEMA_VERSION:
            continue
        if event.get("trust_class") != TrustClass.SERVER_AUTHORITATIVE.value:
            continue
        producer_actor = (event.get("producer"), event.get("actor"))
        if producer_actor not in rule.producer_actors:
            continue
        if not _payload_is_valid(str(event_type), event.get("payload")):
            continue
        projected.append(event)
    return projected
