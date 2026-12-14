from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException, status
from app.schemas.sessions import Session

from app.services.candidate_session_access import require_candidate_session_accessible
from app.core.security import UserContext
from app.services.instrument_snapshot import (
    InstrumentSnapshotError,
    require_instrument_snapshot,
)
from app.repositories.runtime import session_repository
from app.repositories.session_reads import SessionAccess, get_session_access


def get_session_for_access(
    session_id: UUID,
    user: UserContext,
    *,
    allow_reviewer: bool = True,
    access_only: bool = False,
) -> dict:
    if access_only:
        return get_session_access_for_user(session_id, user, allow_reviewer=allow_reviewer).model_dump(mode="json")
    session_obj = session_repository.get_session(session_id)
    if session_obj is None or session_obj.tenant_id != user.tenant_id:
        raise HTTPException(status_code=404, detail="Session not found")
    session = session_obj.model_dump(mode="json")
    try:
        session["_instrument_snapshot"] = require_instrument_snapshot(
            session_obj.instrument_snapshot
        )
    except InstrumentSnapshotError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    _authorize(session, user, allow_reviewer=allow_reviewer)
    return session


def get_session_access_for_user(session_id: UUID, user: UserContext, *, allow_reviewer: bool = True) -> SessionAccess:
    session = get_session_access(session_id)
    if session is None or session.tenant_id != user.tenant_id:
        raise HTTPException(status_code=404, detail="Session not found")
    _authorize(session.model_dump(mode="json"), user, allow_reviewer=allow_reviewer)
    return session


def _authorize(session: dict, user: UserContext, *, allow_reviewer: bool) -> None:
    if user.role == "candidate" and session.get("candidate_id") != user.user_id:
        raise HTTPException(status_code=404, detail="Session not found")
    if user.role == "candidate":
        require_candidate_session_accessible(session)

    if (
        user.role in {"admin", "hiring_manager", "hiring_specialist"}
        and not allow_reviewer
    ):
        raise HTTPException(status_code=403, detail="Forbidden")


def _get_session_for_tenant(session_id: UUID, tenant_id: str) -> Session:
    session = session_repository.get_session(session_id)
    if session is None or session.tenant_id != tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    return session
