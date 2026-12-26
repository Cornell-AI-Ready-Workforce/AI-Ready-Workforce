from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException, status

from app.repositories.runtime import (
    scoring_repository,
    session_repository,
)
from app.repositories.store import store
from app.schemas.sessions import Session
from app.services.score_publication import feedback_required
from app.services.assessment_attempt_family import source_family_id
from app.services.assessment_runs_access import (
    _raise_if_participant_revoked,
    assessment_journey_expired,
)
from app.core.assessment_runs_common import (
    ASSESSMENT_ATTEMPT_ROLE_BASELINE,
    ASSESSMENT_ATTEMPT_ROLE_FINAL_MEMO,
    _now,
)
from app.services.assessment_runs_protocol import (
    _run_attempt_keys,
)
from app.services.assessment_runs_records import (
    _AssessmentRunClosedDuringMutationError,
    _get_run_payload,
    _tenant_participant,
    _update_active_participant,
)
from app.services.assessment_runs_tokens import (
    _hash_token,
    _launch_expires_at,
    _new_launch_token,
)


def task_two_launch_error(source: Session, *, feedback_condition: str) -> str | None:
    """A score report can commit before the worker serves the feedback instance."""
    events = {event.get("event_type") for event in session_repository.list_events(source.id)}
    if "self_reflection_submitted" not in events:
        return "self_reflection_required"
    if "feedback_reaction_submitted" not in events:
        return "feedback_reaction_required"
    if feedback_required(feedback_condition=feedback_condition, attempt_index=1):
        if "feedback_instance_served" not in events:
            return "task1_feedback_pending"
    elif source.policy.get("improvement_bonus", False) and scoring_repository.get_report(source.id) is None:
        return "score_pending"
    return None


def _next_attempt_pack_variant(session_id: UUID, *, attempt_key: str) -> str:
    session = session_repository.get_session(session_id)
    flow_config = (
        session.instrument_snapshot.get("flow_config")
        if session is not None
        and isinstance(session.instrument_snapshot, dict)
        else None
    )
    attempts = (
        flow_config.get("attempts")
        if isinstance(flow_config, dict)
        else None
    )
    if isinstance(attempts, list):
        for attempt in attempts:
            if (
                isinstance(attempt, dict)
                and attempt.get("key") == attempt_key
                and isinstance(attempt.get("pack_variant"), str)
                and attempt["pack_variant"].strip()
            ):
                return attempt["pack_variant"].strip()
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=f"Session flow_config has no pack variant for {attempt_key}.",
    )


def next_assessment_attempt_session_id(policy: dict[str, Any], *, tenant_id: str) -> str | None:
    participant = _tenant_participant(policy.get("assessment_participant_id"), tenant_id=tenant_id)
    if participant is None or participant.get("is_preview"):
        return None
    next_participant = _tenant_participant(
        (participant.get("launch_metadata") or {}).get("next_attempt_participant_id"),
        tenant_id=tenant_id,
    )
    if next_participant is None:
        return None
    next_session_id = next_participant.get("session_id")
    return str(next_session_id) if next_session_id else None


def _ensure_next_assessment_attempt(
    participant_payload: dict[str, Any],
    *,
    session_id: UUID,
    tenant_id: str,
) -> tuple[str | None, str | None, str | None]:
    if participant_payload.get("attempt_role") != ASSESSMENT_ATTEMPT_ROLE_BASELINE:
        return None, None, None
    run_payload = _get_run_payload(
        UUID(str(participant_payload["run_id"])),
        tenant_id=tenant_id,
    )
    selected_attempts = _run_attempt_keys(run_payload)
    current_index = int(participant_payload.get("attempt_index") or 1)
    if current_index >= len(selected_attempts):
        return None, None, None
    next_index = current_index + 1
    next_attempt_key = selected_attempts[next_index - 1]

    metadata = participant_payload.get("launch_metadata") or {}
    existing_next_id = metadata.get("next_attempt_participant_id")
    existing_url = metadata.get("next_attempt_start_url")
    if existing_next_id:
        try:
            next_payload = store.assessment_participants.get(UUID(str(existing_next_id)))
        except ValueError:
            next_payload = None
        if next_payload is not None:
            if next_payload.get("session_id"):
                return None, "Task 2 already launched", str(next_payload["session_id"])
            if isinstance(existing_url, str) and existing_url.strip():
                if assessment_journey_expired(participant_payload):
                    return None, None, None
                return existing_url, _next_attempt_label(next_index), None

    if assessment_journey_expired(participant_payload):
        return None, None, None

    now = _now()
    token = _new_launch_token()
    participant_id = uuid4()
    candidate_id = str(metadata.get("candidate_id") or f"assessment_{str(participant_payload['run_id']).split('-')[0]}_attempt2")
    attempt_group_id = participant_payload.get("attempt_group_id") or str(uuid4())
    pack_variant = _next_attempt_pack_variant(
        session_id,
        attempt_key=next_attempt_key,
    )
    payload = {
        "id": str(participant_id),
        "organization_id": tenant_id,
        "run_id": participant_payload["run_id"],
        "task_family_id": source_family_id(session_id, tenant_id),
        "session_id": None,
        "participant_label": (
            f"{participant_payload['participant_label']} Task {next_index}"
        ),
        "participant_email": participant_payload["participant_email"],
        "launch_token_hash": _hash_token(token),
        "launch_metadata": {
            "candidate_id": candidate_id,
            "source_attempt_participant_id": participant_payload["id"],
            **(
                {"external_ref": dict(metadata["external_ref"])}
                if isinstance(metadata.get("external_ref"), dict)
                else {}
            ),
        },
        "attempt_group_id": attempt_group_id,
        "attempt_index": next_index,
        "attempt_role": ASSESSMENT_ATTEMPT_ROLE_FINAL_MEMO,
        "source_session_id": str(session_id),
        "source_pack_variant": pack_variant,
        "launch_expires_at": _launch_expires_at(now).isoformat(),
        "score_job_id": None,
        "launched_at": None,
        "submitted_at": None,
        "scored_at": None,
        "revoked_at": None,
        "revoked_by_user_id": None,
        "revoke_reason": None,
        "debrief_viewed_at": None,
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    start_url = f"/assessment/start?token={token}"
    try:
        current_payload, linked = _update_active_participant(
            UUID(participant_payload["id"]),
            tenant_id=tenant_id,
            expected_session_id=session_id,
            expected_updated_at=str(participant_payload["updated_at"]),
            active_run_id=UUID(str(participant_payload["run_id"])),
            participant_to_add=payload,
            updates={
                "launch_metadata": {
                    **metadata,
                    "next_attempt_participant_id": str(participant_id),
                    "next_attempt_start_url": start_url,
                },
                "updated_at": now,
            },
        )
    except _AssessmentRunClosedDuringMutationError:
        return None, None, None
    if not linked:
        _raise_if_participant_revoked(current_payload)
        if current_payload is not None:
            current_metadata = current_payload.get("launch_metadata") or {}
            current_url = current_metadata.get("next_attempt_start_url")
            if isinstance(current_url, str) and current_url.strip():
                return current_url, _next_attempt_label(next_index), None
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"assessment participant state changed before Task {next_index}",
        )
    return start_url, _next_attempt_label(next_index), None


def _next_attempt_label(attempt_index: int) -> str:
    # COPY? Provisional candidate-facing next-attempt action.
    return f"Start Task {attempt_index}"
