"""Session data that the run CSV reads for all participants at once."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from app.db.router import get_session_for_tenant
from app.db.id_array import any_id
from app.models.entities import SubmissionReviewModel
from app.models.sessions import SessionModel
from app.repositories.store import store
from app.schemas.assessments import AssessmentParticipant


def export_inputs(
    participants: list[AssessmentParticipant], tenant_id: str,
) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    """The role context and the submission reviews of each participant session, by session id."""
    session_ids = [str(participant.session_id) for participant in participants if participant.session_id is not None]
    if not session_ids:
        return {}, {}
    with get_session_for_tenant(tenant_id) as db:
        role_contexts = {session_id: role_context for session_id, role_context in db.execute(
            select(SessionModel.id, SessionModel.policy["role_context"]).where(
                SessionModel.tenant_id == tenant_id, SessionModel.id == any_id(session_ids),
            ))}
    reviews: dict[str, list[dict[str, Any]]] = {}
    for payload in store.submission_reviews.values_where(
        SubmissionReviewModel.session_id == any_id(session_ids), tenant_id=tenant_id,
    ):
        reviews.setdefault(str(payload["session_id"]), []).append(payload)
    return role_contexts, reviews
