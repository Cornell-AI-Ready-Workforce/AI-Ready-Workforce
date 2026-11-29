"""Re-entry of a participant's existing assessment session."""

from typing import Any
from uuid import UUID

from fastapi import HTTPException, status

from app.core.candidate_session import CANDIDATE_MUTABLE_SESSION_STATUSES
from app.repositories.runtime import session_repository
from app.schemas.sessions import Session
from app.services.assessment_runs_access import _raise_if_participant_revoked, require_assessment_participant_accessible
from app.services.retired_score_guard import refuse_retired_snapshot
from app.services.source_pack_workspace import (
    SourcePackWorkspaceSeedError,
    frozen_instrument_workspace_seed_plan,
    seed_generated_source_pack_workspace,
)


def require_launch_accessible(participant: dict[str, Any]) -> None:
    """The access check of a launch.

    An open session frozen on a retired protocol refuses first (L541): its score job cannot run. The refusal
    comes before an expired journey freezes the session and before the launch writes anything. A session
    submitted before the request keeps its final state. A new Task 2 whose source Task 1 is frozen on a retired
    protocol refuses the same way: its score job needs a steps_v1 Task 1 record.
    """
    _raise_if_participant_revoked(participant)
    session_id = participant.get("session_id")
    session = session_repository.get_session(UUID(str(session_id))) if session_id else None
    if (session is not None and session.tenant_id == participant["organization_id"]
            and session.status in CANDIDATE_MUTABLE_SESSION_STATUSES):
        refuse_retired_snapshot(session.instrument_snapshot)
    source_id = participant.get("source_session_id")
    source = session_repository.get_session(UUID(str(source_id))) if source_id and not session_id else None
    if source is not None and source.tenant_id == participant["organization_id"]:
        refuse_retired_snapshot(source.instrument_snapshot)
    require_assessment_participant_accessible(participant)


def seed_reentered_session(session: Session, *, tenant_id: str) -> None:
    """Seed the workspace of a re-entered session."""
    try:
        seed_plan = frozen_instrument_workspace_seed_plan(
            session.instrument_snapshot,
            tenant_id=tenant_id,
        )
        seed_generated_source_pack_workspace(str(session.id), seed_plan)
    except SourcePackWorkspaceSeedError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Assessment workspace seed failed: {exc}",
        ) from exc
