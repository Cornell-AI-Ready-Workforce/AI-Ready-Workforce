from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import update

from app.db.router import (
    get_session_for_current_tenant,
)
from app.models.sessions import (
    SessionModel,
)

from app.schemas.assessments import (
    CandidateSessionBootstrap,
)
from app.repositories.runtime import (
    session_repository,
)
from app.core.assessment_runs_common import (
    ASSESSMENT_ATTEMPT_ROLE_FINAL_MEMO,
    _now,
)


def _void_unclaimed_launch_session(
    session_id: UUID,
    *,
    tenant_id: str,
) -> None:
    with get_session_for_current_tenant() as db:
        # Seeding already committed append-only events. Preserve their FK
        # parents, but make a failed or losing launch inaccessible.
        db.execute(
            update(SessionModel)
            .where(SessionModel.id == str(session_id))
            .where(SessionModel.tenant_id == tenant_id)
            .values(status="void", updated_at=_now())
        )
        db.commit()


def _session_start_url(*, session_id: UUID) -> str:
    return f"/session/{session_id}/start"


def _session_bootstrap(
    *,
    session_id: UUID,
    candidate_id: str,
    tenant_id: str,
    task_family_id: UUID,
) -> CandidateSessionBootstrap:
    return CandidateSessionBootstrap(
        session_id=session_id,
        candidate_id=candidate_id,
        organization_id=tenant_id,
        task_family_id=task_family_id,
    )


_PREVIEW_FAMILY_STATUSES = {
    "generated",
    "review_changes_requested",
    "approved",
    "published",
}


def _inherited_attempt_preflight(
    participant_payload: dict[str, Any],
    *,
    tenant_id: str,
    candidate_id: str,
    task_family_id: UUID,
) -> UUID | None:
    if participant_payload.get("attempt_role") != ASSESSMENT_ATTEMPT_ROLE_FINAL_MEMO:
        return None
    source_session_id = participant_payload.get("source_session_id")
    if not source_session_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Task 2 has no source session for preflight inheritance.",
        )
    source_id = UUID(str(source_session_id))
    source_session = session_repository.get_session(source_id)
    if (
        source_session is None
        or source_session.tenant_id != tenant_id
        or source_session.candidate_id != candidate_id
        or source_session.task_family_id != task_family_id
        or source_session.status == "void"
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Task 2 source session is unavailable for preflight inheritance.",
        )
    acknowledged = any(
        event.get("event_type") == "candidate_preflight_acknowledged"
        for event in session_repository.list_events(source_id)
    )
    if not acknowledged:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Task 1 preflight is incomplete and cannot be inherited.",
        )
    return source_id
