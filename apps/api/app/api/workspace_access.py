"""Candidate workspace access guards, moved out of endpoints/candidate_workspace.py to keep it in its size baseline.

Reads stay sealed until the preflight acknowledgement; writes need an open, unexpired session on a live protocol.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException, status

from app.core.candidate_session import CANDIDATE_MUTABLE_SESSION_STATUSES
from app.core.security import UserContext
from app.repositories.session_clock import PAUSED_DETAIL, mutation_refusal, timebox_fields
from app.repositories.session_reads import frozen_snapshot_protocol, refuse_retired_frozen_protocol
from app.repositories.workspace_poll import has_preflight_acknowledgement
from app.repositories.runtime import session_repository
from app.services.candidate_session_access import require_session_assessment_run_open

WORKSPACE_MUTATION_CLOSED_DETAIL = "candidate_workspace_mutation_closed"


def _require_workspace_readable(
    session: dict,
    user: UserContext,
    *,
    events: list[dict] | None = None,
) -> None:
    """WS19 P-2: assessment task materials stay sealed until the preflight
    acknowledgement starts the clock. Candidate reads only; post-submission
    reads (the feedback flow) stay open."""
    if user.role != "candidate":
        return
    from app.services.assessment_preflight import (
        has_candidate_preflight_acknowledgement,
        is_assessment_session,
    )

    if not is_assessment_session(session):
        return
    policy = session.get("policy") if isinstance(session.get("policy"), dict) else {}
    if policy.get("is_preview"):
        return
    session_status = str(session.get("status") or "").strip().lower()
    if session_status not in CANDIDATE_MUTABLE_SESSION_STATUSES:
        return
    acknowledged = (
        has_preflight_acknowledgement(str(session["id"]), tenant_id=user.tenant_id)
        if events is None
        else has_candidate_preflight_acknowledgement(UUID(str(session["id"])), events=events)
    )
    if not acknowledged:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="candidate_preflight_required",
        )


def refuse_retired_workspace(session: dict) -> None:
    """Item 41 (D1): a session frozen on a retired protocol takes no workspace write; a malformed one keeps its error."""
    refuse_retired_frozen_protocol(frozen_snapshot_protocol(session["_instrument_snapshot"]))


def _require_workspace_mutable(session: dict, user: UserContext) -> None:
    refuse_retired_workspace(session)
    _require_workspace_readable(session, user)
    session_status = str(session.get("status") or "").strip().lower()
    if session_status not in CANDIDATE_MUTABLE_SESSION_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=WORKSPACE_MUTATION_CLOSED_DETAIL,
        )
    if refusal := mutation_refusal(session):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=refusal,
        )
    require_session_assessment_run_open(session)


def visible_timebox_fields(session, user: UserContext, *, events: list[dict] | None = None) -> dict:
    fields = timebox_fields(session, events=events)
    status_value = session.get("status") if isinstance(session, dict) else session.status
    if fields["timebox_state"] == "paused" and (
        user.role != "candidate" or status_value not in CANDIDATE_MUTABLE_SESSION_STATUSES
    ):
        # The paused page applies only to a candidate who can resume.
        fields.update(timebox_state="running", timebox_remaining_seconds=None)
    return fields


def record_artifact_view(session: dict) -> bool:
    if session["status"] not in CANDIDATE_MUTABLE_SESSION_STATUSES:
        return False
    refusal = mutation_refusal(session)
    if refusal == PAUSED_DETAIL:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=refusal)
    return refusal is None


def record_artifact_open(session_id: UUID, artifact: dict, open_trigger: str) -> None:
    latest_revision = artifact.get("latest_revision") if isinstance(artifact.get("latest_revision"), dict) else {}
    metadata = latest_revision.get("metadata") if isinstance(latest_revision.get("metadata"), dict) else {}
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "workspace_artifact_opened",
                "payload": {
                    "trigger": open_trigger,
                    "artifact_id": artifact["artifact_id"],
                    "artifact_type": artifact["artifact_type"],
                    "title": artifact["title"],
                    "path": metadata.get("path") or artifact["title"],
                    "status": artifact["status"],
                    "content_hash": latest_revision.get("content_hash"),
                    "revision_id": latest_revision.get("revision_id"),
                    "revision_number": latest_revision.get("revision_number"),
                    "source_pack_id": metadata.get("source_pack_id"),
                    "material_id": metadata.get("material_id"),
                },
            }
        ], producer="candidate_workspace",
    )
