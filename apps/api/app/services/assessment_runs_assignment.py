from __future__ import annotations

import secrets
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select, update

from app.db.router import (
    get_session_for_current_tenant,
)
from app.models.assessments import (
    AssessmentParticipantModel,
)

from app.repositories.runtime import session_repository
from app.schemas.contracts import AssessmentRunPolicy
from app.schemas.sessions import Session
from app.schemas.run_arms import (
    ConditionAssignment,
    FeedbackCondition,
)
from app.core.assessment_runs_common import _now


_FEEDBACK_CONDITIONS: tuple[FeedbackCondition, ...] = (
    "self_reflection",
    "ai_feedback",
    "ai_feedback_chat",
)


def run_arm_refusal(task_count: int, assignment: ConditionAssignment, condition: FeedbackCondition | None) -> dict[str, str] | None:
    if task_count < 2 and (assignment == 'randomized' or condition not in ('ai_feedback', 'ai_feedback_chat')):
        return {'detail': 'Feedback arm needs a family with two tasks.', 'error_code': 'feedback_arm_requires_two_tasks'}
    return None


def launch_feedback_condition(condition: FeedbackCondition, *, task_count: int) -> FeedbackCondition:
    """Keep the requested arm, except stored one-task control runs retain ai_feedback (L550)."""
    return condition if task_count > 1 or condition == "ai_feedback_chat" else "ai_feedback"


def _assign_randomized_feedback_condition(
    *,
    run_id: UUID,
    participant_id: UUID,
    tenant_id: str,
    two_tasks: bool,
    transfer_study: bool,
) -> FeedbackCondition:
    with get_session_for_current_tenant() as db:
        rows = db.execute(
            select(
                AssessmentParticipantModel.id,
                AssessmentParticipantModel.feedback_condition,
            )
            .where(AssessmentParticipantModel.organization_id == tenant_id)
            .where(AssessmentParticipantModel.run_id == str(run_id))
            .where(AssessmentParticipantModel.revoked_at.is_(None))
            .where(AssessmentParticipantModel.id == str(participant_id))
        ).all()
        current_assignment = next(
            (
                condition
                for row_id, condition in rows
                if row_id == str(participant_id)
            ),
            None,
        )
        if current_assignment is not None:
            db.commit()
            return current_assignment
        if not any(row_id == str(participant_id) for row_id, _condition in rows):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="assessment link not found",
            )

        # Stored randomized one-task runs retain ai_feedback (L550).
        arms: tuple[FeedbackCondition, ...] = ("self_reflection", "ai_feedback_chat") if transfer_study else _FEEDBACK_CONDITIONS
        assignment: FeedbackCondition = secrets.choice(arms) if two_tasks else "ai_feedback"

        updated = db.execute(
            update(AssessmentParticipantModel)
            .where(AssessmentParticipantModel.id == str(participant_id))
            .where(AssessmentParticipantModel.organization_id == tenant_id)
            .where(AssessmentParticipantModel.run_id == str(run_id))
            .where(AssessmentParticipantModel.revoked_at.is_(None))
            .where(AssessmentParticipantModel.feedback_condition.is_(None))
            .values(feedback_condition=assignment, updated_at=_now())
        )
        if updated.rowcount != 1:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="assessment link not found",
            )
        db.commit()
        return assignment


def _session_feedback_condition(session: Session) -> FeedbackCondition:
    value = (
        session.policy.get("feedback_condition")
        if isinstance(session.policy, dict)
        else None
    )
    # Sessions minted before the feedback-condition RCT ran the AI-feedback
    # journey, so runtime gates preserve that behavior when the key is absent.
    if value is None:
        return "ai_feedback"
    if value in _FEEDBACK_CONDITIONS:
        return value
    raise ValueError(f"unsupported feedback condition: {value}")


def _assigned_feedback_condition(
    *,
    participant_payload: dict[str, Any],
    run_payload: dict[str, Any] | None,
    run_policy: AssessmentRunPolicy,
    tenant_id: str,
) -> str:
    source_session_id = participant_payload.get("source_session_id")
    if source_session_id:
        source_session = session_repository.get_session(UUID(str(source_session_id)))
        if source_session is None or source_session.tenant_id != tenant_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Task 2 source session is unavailable for condition inheritance.",
            )
        return _session_feedback_condition(source_session)
    if run_policy.condition_assignment == "fixed" or run_payload is None:
        return run_policy.feedback_condition
    assignment = participant_payload.get("feedback_condition")
    if assignment not in _FEEDBACK_CONDITIONS:
        raise RuntimeError("randomized_feedback_condition_assignment_missing")
    return assignment
