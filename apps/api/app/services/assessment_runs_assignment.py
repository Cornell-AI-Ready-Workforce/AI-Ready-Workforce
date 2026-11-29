from __future__ import annotations

import secrets
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select, update

from app.db.router import (
    get_session_for_current_tenant,
)
from app.models.assessments import (
    AssessmentParticipantModel,
)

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
        assignment: FeedbackCondition = secrets.choice(_FEEDBACK_CONDITIONS) if two_tasks else "ai_feedback"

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
