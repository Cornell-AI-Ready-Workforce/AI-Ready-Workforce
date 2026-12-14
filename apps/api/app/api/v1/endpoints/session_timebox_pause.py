from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import require_roles
from app.api.v1.endpoints.session_access import _get_session_for_tenant
from app.api.workspace_access import _require_workspace_readable, refuse_retired_workspace
from app.core.security import UserContext
from app.schemas.common import ErrorResponse
from app.schemas.sessions import SessionTimeboxResponse
from app.services.candidate_session_access import (
    require_candidate_session_accessible,
    require_session_assessment_run_open,
)
from app.services.session_timebox_pause import pause_session_timebox, resume_session_timebox

router = APIRouter(prefix="/v1/sessions", tags=["sessions"], responses={409: {"model": ErrorResponse}})


def _clock_owner(session_id: UUID, user: UserContext = Depends(require_roles("candidate"))) -> UserContext:
    session = _get_session_for_tenant(session_id, user.tenant_id)
    if session.candidate_id != user.user_id:
        raise HTTPException(status_code=403, detail="Forbidden")
    require_candidate_session_accessible(session)
    workspace = {**session.model_dump(mode="json"), "_instrument_snapshot": session.instrument_snapshot}
    refuse_retired_workspace(workspace)
    _require_workspace_readable(workspace, user)
    require_session_assessment_run_open(session)
    return user


@router.post("/{session_id}/timebox/pause", response_model=SessionTimeboxResponse)
def pause_timebox(session_id: UUID, user: UserContext = Depends(_clock_owner)) -> dict:
    return pause_session_timebox(session_id, tenant_id=user.tenant_id)


@router.post("/{session_id}/timebox/resume", response_model=SessionTimeboxResponse)
def resume_timebox(session_id: UUID, user: UserContext = Depends(_clock_owner)) -> dict:
    return resume_session_timebox(session_id, tenant_id=user.tenant_id)
