"""Producer registry (WS10 A1).

Every ``append_events`` caller declares which producer it is; the registry maps
that producer to the server-assigned ``actor`` stamped on each event. The actor
is authority-derived, never read from the (client-influenced) event payload.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from copy import deepcopy
from typing import Any, Iterable
from uuid import uuid4

from app.events.envelope import (
    Actor,
    EventValidationError,
    SCHEMA_VERSION,
    EVENT_PAYLOAD_SCHEMA_VERSION,
    StreamEvent,
    TrustClass,
    now,
)
from app.events.feedback_chat_payload import validate_feedback_chat_payload


@dataclass(frozen=True)
class Producer:
    name: str
    actor: Actor
    trust_class: TrustClass


@dataclass(frozen=True)
class EventDefinition:
    """Producer, privacy, scoring, and payload version contract for an event type.

    Appends check producer, payload version and type-specific rules.
    Use content references for purgeable bodies.
    """

    event_type: str
    allowed_producers: frozenset[str]
    privacy_class: str
    scoring_eligible: bool = False
    payload_schema_version: str = EVENT_PAYLOAD_SCHEMA_VERSION


def _event_definition(
    event_type: str,
    *allowed_producers: str,
    privacy_class: str = "metadata",
    scoring_eligible: bool = False,
) -> EventDefinition:
    return EventDefinition(
        event_type=event_type,
        allowed_producers=frozenset(allowed_producers),
        privacy_class=privacy_class,
        scoring_eligible=scoring_eligible,
    )


# Registered producers, keyed by the name each call site passes to append_events.
PRODUCERS: dict[str, Producer] = {
    "session_ingest": Producer(
        "session_ingest", Actor.CANDIDATE, TrustClass.CLIENT_OBSERVED
    ),
    "session_lifecycle": Producer(
        "session_lifecycle", Actor.SYSTEM, TrustClass.SERVER_AUTHORITATIVE
    ),
    "candidate_workspace": Producer(
        "candidate_workspace", Actor.CANDIDATE, TrustClass.SERVER_AUTHORITATIVE
    ),
    "candidate_workspace_system": Producer(
        "candidate_workspace_system", Actor.SYSTEM, TrustClass.SERVER_AUTHORITATIVE
    ),
    "assistant": Producer(
        "assistant", Actor.ASSISTANT, TrustClass.SERVER_AUTHORITATIVE
    ),
    "assistant_tools": Producer(
        "assistant_tools", Actor.ASSISTANT, TrustClass.SERVER_AUTHORITATIVE
    ),
    "assistant_changeset": Producer(
        "assistant_changeset", Actor.ASSISTANT, TrustClass.SERVER_AUTHORITATIVE
    ),
    "assistant_feedback": Producer(
        "assistant_feedback", Actor.CANDIDATE, TrustClass.SERVER_AUTHORITATIVE
    ),
    "deliverables": Producer(
        "deliverables", Actor.CANDIDATE, TrustClass.SERVER_AUTHORITATIVE
    ),
    "oral_responses": Producer(
        "oral_responses", Actor.CANDIDATE, TrustClass.SERVER_AUTHORITATIVE
    ),
    "execution_runtime": Producer(
        "execution_runtime", Actor.SYSTEM, TrustClass.SERVER_AUTHORITATIVE
    ),
    "scorer": Producer("scorer", Actor.SCORER, TrustClass.SERVER_AUTHORITATIVE),
    "reviewer": Producer(
        "reviewer", Actor.REVIEWER, TrustClass.SERVER_AUTHORITATIVE
    ),
    # WS10 A2: retention purge appends a `raw_content_purged` fact (append-only,
    # never a row rewrite). Actor is the automated retention system.
    "retention": Producer(
        "retention", Actor.SYSTEM, TrustClass.SERVER_AUTHORITATIVE
    ),
}


# Each event type must list every producer authorized to append it.
# The registry rejects unknown event types and unlisted producers.
EVENT_DEFINITIONS: dict[str, EventDefinition] = {
    "ai_boundary_attempt": _event_definition(
        "ai_boundary_attempt", "assistant", scoring_eligible=True
    ),
    "ai_output_verified": _event_definition(
        "ai_output_verified", "session_ingest"
    ),
    "ai_prompt_sent": _event_definition(
        "ai_prompt_sent",
        "session_ingest",
        privacy_class="legacy_embedded_content",
    ),
    "ai_revision_after_feedback": _event_definition(
        "ai_revision_after_feedback", "session_ingest"
    ),
    "ai_suggestion_rejected": _event_definition(
        "ai_suggestion_rejected", "session_ingest"
    ),
    "artifact_revision_after_ai_response": _event_definition(
        "artifact_revision_after_ai_response", "session_ingest"
    ),
    "artifact_revision_restored": _event_definition(
        "artifact_revision_restored", "candidate_workspace", scoring_eligible=True
    ),
    "artifact_revision_saved": _event_definition(
        "artifact_revision_saved", "candidate_workspace", scoring_eligible=True
    ),
    "artifact_save_conflicted": _event_definition(
        "artifact_save_conflicted", "candidate_workspace", scoring_eligible=True
    ),
    "assistant_blocked": _event_definition(
        "assistant_blocked",
        "assistant",
        privacy_class="legacy_embedded_content",
        scoring_eligible=True,
    ),
    "assistant_changeset_prepare_completed": _event_definition(
        "assistant_changeset_prepare_completed",
        "assistant_changeset",
        scoring_eligible=True,
    ),
    "assistant_changeset_prepare_failed": _event_definition(
        "assistant_changeset_prepare_failed",
        "assistant_changeset",
        scoring_eligible=True,
    ),
    "assistant_changeset_prepare_requested": _event_definition(
        "assistant_changeset_prepare_requested",
        "assistant_changeset",
        scoring_eligible=True,
    ),
    "assistant_changeset_prepared": _event_definition(
        "assistant_changeset_prepared", "assistant_tools", scoring_eligible=True
    ),
    "assistant_context_read": _event_definition(
        "assistant_context_read", "assistant_tools", scoring_eligible=True
    ),
    "assistant_feedback_rated": _event_definition(
        "assistant_feedback_rated", "assistant_feedback"
    ),
    "assistant_message": _event_definition(
        "assistant_message",
        "assistant",
        privacy_class="legacy_embedded_content",
        scoring_eligible=True,
    ),
    "assistant_output_staged": _event_definition(
        "assistant_output_staged", "assistant", "assistant_tools", scoring_eligible=True
    ),
    "assistant_turn_completed": _event_definition(
        "assistant_turn_completed",
        "assistant",
        privacy_class="legacy_embedded_content",
        scoring_eligible=True,
    ),
    "assistant_turn_cancelled": _event_definition(
        "assistant_turn_cancelled",
        "assistant",
        scoring_eligible=True,
    ),
    "assistant_turn_failed": _event_definition(
        "assistant_turn_failed",
        "assistant",
        "assistant_changeset",
        scoring_eligible=True,
    ),
    "assistant_turn_resume_claimed": _event_definition(
        "assistant_turn_resume_claimed", "assistant"
    ),
    "assistant_turn_retry_requested": _event_definition(
        "assistant_turn_retry_requested", "assistant", scoring_eligible=True
    ),
    "assistant_turn_started": _event_definition(
        "assistant_turn_started", "assistant", scoring_eligible=True
    ),
    "assistant_workspace_tool_completed": _event_definition(
        "assistant_workspace_tool_completed",
        "assistant",
        "assistant_changeset",
        scoring_eligible=True,
    ),
    "assistant_workspace_tool_failed": _event_definition(
        "assistant_workspace_tool_failed",
        "assistant",
        "assistant_changeset",
        scoring_eligible=True,
    ),
    "assistant_workspace_tool_requested": _event_definition(
        "assistant_workspace_tool_requested", "assistant", "assistant_changeset"
    ),
    "candidate_paste": _event_definition("candidate_paste", "session_ingest"),
    "tab_visibility_changed": _event_definition("tab_visibility_changed", "session_ingest"),
    "window_focus_changed": _event_definition("window_focus_changed", "session_ingest"),
    "candidate_preflight_acknowledged": _event_definition(
        "candidate_preflight_acknowledged", "session_ingest", "session_lifecycle"
    ),
    "candidate_workspace_submission_integrity_failed": _event_definition(
        "candidate_workspace_submission_integrity_failed", "session_lifecycle"
    ),
    "candidate_workspace_artifact_lineage_corrupt": _event_definition(
        "candidate_workspace_artifact_lineage_corrupt", "candidate_workspace_system"
    ),
    "context_added_to_chat": _event_definition(
        "context_added_to_chat", "candidate_workspace", scoring_eligible=True
    ),
    "context_removed": _event_definition(
        "context_removed", "candidate_workspace"
    ),
    "assistant_prompt_context_bound": _event_definition(
        "assistant_prompt_context_bound", "assistant"
    ),
    "check_logged": _event_definition("check_logged", "session_ingest"),
    "checkpoint_saved": _event_definition("checkpoint_saved", "session_ingest"),
    "changeset_allowed": _event_definition(
        "changeset_allowed", "candidate_workspace", scoring_eligible=True
    ),
    "changeset_applied": _event_definition(
        "changeset_applied", "candidate_workspace_system", scoring_eligible=True
    ),
    "changeset_apply_failed": _event_definition(
        "changeset_apply_failed", "candidate_workspace_system", scoring_eligible=True
    ),
    "changeset_chat_opened": _event_definition(
        "changeset_chat_opened", "candidate_workspace", scoring_eligible=True
    ),
    "changeset_created": _event_definition(
        "changeset_created",
        "assistant_changeset",
        "candidate_workspace",
        privacy_class="legacy_embedded_content",
        scoring_eligible=True,
    ),
    "changeset_denied": _event_definition(
        "changeset_denied", "candidate_workspace", scoring_eligible=True
    ),
    "changeset_staled": _event_definition(
        "changeset_staled", "candidate_workspace_system", scoring_eligible=True
    ),
    "changeset_superseded": _event_definition(
        "changeset_superseded",
        "assistant_changeset",
        "candidate_workspace",
        scoring_eligible=True,
    ),
    "defense_session_created": _event_definition(
        "defense_session_created", "session_lifecycle", scoring_eligible=True
    ),
    "deliverable_submitted": _event_definition(
        "deliverable_submitted", "deliverables", scoring_eligible=True
    ),
    "copilot_invoked": _event_definition("copilot_invoked", "session_ingest"),
    "copilot_output_accepted": _event_definition(
        "copilot_output_accepted", "session_ingest"
    ),
    "copilot_output_edited": _event_definition(
        "copilot_output_edited", "session_ingest"
    ),
    "copy_paste_detected": _event_definition(
        "copy_paste_detected", "session_ingest"
    ),
    "cowork_tour_terminated": _event_definition(
        "cowork_tour_terminated", "session_ingest"
    ),
    "dashboard_filter_applied": _event_definition(
        "dashboard_filter_applied", "session_ingest"
    ),
    "feedback_reaction_submitted": _event_definition(
        "feedback_reaction_submitted",
        "session_ingest",
        privacy_class="legacy_embedded_content",
    ),
    "feedback_chat_opened": _event_definition(
        "feedback_chat_opened", "session_lifecycle", privacy_class="content_reference",
    ),
    "feedback_chat_message_submitted": _event_definition(
        "feedback_chat_message_submitted", "session_lifecycle", privacy_class="content_reference",
    ),
    "feedback_chat_reply_delivered": _event_definition(
        "feedback_chat_reply_delivered", "session_lifecycle", privacy_class="content_reference",
    ),
    "feedback_chat_reply_failed": _event_definition(
        "feedback_chat_reply_failed", "session_lifecycle", privacy_class="content_reference",
    ),
    "feedback_chat_closed": _event_definition(
        "feedback_chat_closed", "session_lifecycle", privacy_class="content_reference",
    ),
    "feedback_chat_label_flagged": _event_definition(
        "feedback_chat_label_flagged", "session_lifecycle", privacy_class="content_reference",
    ),
    "feedback_instance_served": _event_definition(
        "feedback_instance_served", "session_lifecycle", privacy_class="content_reference",
    ),
    "feedback_instance_displayed": _event_definition(
        "feedback_instance_displayed", "session_ingest",
    ),
    "self_assessment_submitted": _event_definition(
        "self_assessment_submitted",
        "session_ingest",
        privacy_class="legacy_embedded_content",
    ),
    "self_reflection_submitted": _event_definition(
        "self_reflection_submitted",
        "session_ingest",
        privacy_class="legacy_embedded_content",
    ),
    "final_response_captured": _event_definition(
        "final_response_captured", "session_lifecycle", scoring_eligible=True
    ),
    "html_surface_event": _event_definition(
        "html_surface_event", "session_ingest"
    ),
    "html_surface_loaded": _event_definition(
        "html_surface_loaded", "session_ingest"
    ),
    "html_surface_message_rejected": _event_definition(
        "html_surface_message_rejected", "session_ingest"
    ),
    "html_surface_origin_rejected": _event_definition(
        "html_surface_origin_rejected", "session_ingest"
    ),
    "html_surface_state_patch": _event_definition(
        "html_surface_state_patch", "session_ingest"
    ),
    "html_surface_submitted": _event_definition(
        "html_surface_submitted", "session_ingest"
    ),
    "html_surface_validation_error": _event_definition(
        "html_surface_validation_error", "session_ingest"
    ),
    "idle_spike_detected": _event_definition(
        "idle_spike_detected", "session_ingest"
    ),
    "notice_acknowledged": _event_definition(
        "notice_acknowledged", "session_ingest"
    ),
    "oral_response_transcribed": _event_definition(
        "oral_response_transcribed", "oral_responses", scoring_eligible=True
    ),
    "oral_response_transcription_failed": _event_definition(
        "oral_response_transcription_failed", "oral_responses", scoring_eligible=True
    ),
    "oral_response_uploaded": _event_definition(
        "oral_response_uploaded", "oral_responses", scoring_eligible=True
    ),
    "oral_response_seeded": _event_definition(
        "oral_response_seeded", "scorer", scoring_eligible=True
    ),
    "workspace_dictation_failed": _event_definition(
        "workspace_dictation_failed", "candidate_workspace"
    ),
    "workspace_dictation_transcribed": _event_definition(
        "workspace_dictation_transcribed", "candidate_workspace"
    ),
    "practice_session_launched": _event_definition(
        "practice_session_launched", "session_lifecycle"
    ),
    "preflight_completed": _event_definition(
        "preflight_completed", "session_ingest", "session_lifecycle"
    ),
    "python_code_run": _event_definition(
        "python_code_run", "execution_runtime", scoring_eligible=True
    ),
    "raw_content_purged": _event_definition(
        "raw_content_purged", "retention"
    ),
    "reviewer_evidence_highlight_added": _event_definition(
        "reviewer_evidence_highlight_added", "reviewer"
    ),
    "score_evidence_gap": _event_definition(
        "score_evidence_gap", "scorer"
    ),
    "score_evidence_signals_missing": _event_definition(
        "score_evidence_signals_missing", "scorer"
    ),
    "session_started": _event_definition(
        "session_started", "session_lifecycle", scoring_eligible=True
    ),
    "session_submitted": _event_definition(
        "session_submitted", "session_lifecycle", scoring_eligible=True
    ),
    "session_time_expired": _event_definition(
        "session_time_expired", "session_lifecycle"
    ),
    "session_timebox_started": _event_definition(
        "session_timebox_started", "session_lifecycle"
    ),
    "session_timebox_tour_deferred": _event_definition(
        "session_timebox_tour_deferred", "session_lifecycle"
    ),
    "session_voided": _event_definition(
        "session_voided", "session_lifecycle"
    ),
    "sql_query_error": _event_definition(
        "sql_query_error", "execution_runtime", scoring_eligible=True
    ),
    "sql_query_run": _event_definition(
        "sql_query_run", "execution_runtime", scoring_eligible=True
    ),
    "tab_blur_detected": _event_definition(
        "tab_blur_detected", "session_ingest"
    ),
    "verification_step_completed": _event_definition(
        "verification_step_completed", "execution_runtime", scoring_eligible=True
    ),
    "workspace_artifact_opened": _event_definition(
        "workspace_artifact_opened", "candidate_workspace", scoring_eligible=True
    ),
    "workspace_artifact_viewed": _event_definition(
        "workspace_artifact_viewed", "candidate_workspace", scoring_eligible=True
    ),
    "workspace_deliverable_selection_changed": _event_definition(
        "workspace_deliverable_selection_changed",
        "candidate_workspace",
        "candidate_workspace_system",
    ),
    "workspace_source_attached": _event_definition(
        "workspace_source_attached", "candidate_workspace"
    ),
    "workspace_message_appended": _event_definition(
        "workspace_message_appended",
        "assistant",
        "candidate_workspace",
        "candidate_workspace_system",
        privacy_class="legacy_embedded_content",
        scoring_eligible=True,
    ),
}


def resolve_producer(name: str) -> Producer:
    try:
        return PRODUCERS[name]
    except KeyError:
        raise EventValidationError(f"unknown event producer {name!r}") from None


def resolve_event_definition(event_type: str, *, producer: str) -> EventDefinition:
    try:
        definition = EVENT_DEFINITIONS[event_type]
    except KeyError:
        raise EventValidationError(f"unknown event type {event_type!r}") from None
    if producer not in definition.allowed_producers:
        raise EventValidationError(
            f"producer {producer!r} is not allowed for event type {event_type!r}"
        )
    return definition


def upcast_event_payload(
    event_type: str,
    payload: dict[str, Any],
    *,
    from_version: str,
) -> dict[str, Any]:
    definition = EVENT_DEFINITIONS.get(event_type)
    if definition is None:
        raise EventValidationError(f"unknown event type {event_type!r}")
    if from_version not in {SCHEMA_VERSION, definition.payload_schema_version}:
        raise EventValidationError(
            f"unsupported payload schema version {from_version!r} for event type {event_type!r}"
        )
    return deepcopy(payload)


def _coerce_occurred_at(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        return datetime.fromisoformat(value)
    return now()


def build_stream_events(
    events: Iterable[Any],
    *,
    producer: str,
) -> list[StreamEvent]:
    """Validate raw events and stamp the server envelope for a producer.

    Accepts dicts or objects exposing ``model_dump`` (e.g. ``EventItem``). The
    ``actor`` is taken from the producer; any ``actor`` key on the event is
    ignored. ``producer_event_id`` is honored when supplied (idempotency opt-in)
    and minted otherwise.
    """
    resolved = resolve_producer(producer)
    built: list[StreamEvent] = []
    for event in events:
        if hasattr(event, "model_dump"):
            data = event.model_dump(mode="json")
        elif isinstance(event, dict):
            data = event
        else:
            raise EventValidationError(f"event must be a mapping, got {type(event)!r}")

        event_type = data.get("event_type")
        if not isinstance(event_type, str) or not event_type.strip():
            raise EventValidationError("event_type is required and must be a non-empty string")
        definition = resolve_event_definition(event_type, producer=resolved.name)

        payload = data.get("payload", {})
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            raise EventValidationError("payload must be an object")
        if event_type == "workspace_artifact_opened" and "trigger" in payload:
            if payload["trigger"] not in ("candidate", "assistant_update"):
                raise EventValidationError("workspace artifact open trigger is invalid")
        if event_type == "workspace_artifact_viewed" and payload.get("view_mode") not in ("preview", "source", "history"):
            raise EventValidationError("workspace artifact view mode is invalid")

        if event_type.startswith("feedback_chat_"):
            validate_feedback_chat_payload(event_type, payload)

        event_schema_version = data.get(
            "event_schema_version", definition.payload_schema_version
        )
        if event_schema_version != definition.payload_schema_version:
            raise EventValidationError(
                f"new appends require payload schema version {definition.payload_schema_version!r}"
            )

        raw_producer_event_id = data.get("producer_event_id")
        producer_event_id = str(raw_producer_event_id) if raw_producer_event_id else uuid4().hex

        built.append(
            StreamEvent(
                event_type=event_type,
                payload=payload,
                actor=resolved.actor,
                producer=resolved.name,
                trust_class=resolved.trust_class,
                occurred_at=_coerce_occurred_at(data.get("occurred_at")),
                schema_version=SCHEMA_VERSION,
                event_schema_version=event_schema_version,
                producer_event_id=producer_event_id,
            )
        )
    return built
