from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, status

from app.api.deps import require_roles
from app.core.security import UserContext
from app.schemas.contracts import (
    CalibrationAdjudicationCreateRequest,
    CalibrationAdjudicationRecord,
    ReviewerEvidenceHighlightCreateRequest,
    ReviewerEvidenceHighlightRecord,
    ReviewerSubmissionSnapshot,
    SubmissionReviewCreateRequest,
    SubmissionReviewRecord,
)
from app.services.submission_reviews import (
    add_reviewer_evidence_highlight,
    get_submission_snapshot,
    submit_calibration_adjudication,
    submit_review,
)

router = APIRouter(prefix="/v1/submissions", tags=["submissions"])


@router.get("/{session_id}", response_model=ReviewerSubmissionSnapshot)
def get_submission(
    session_id: UUID,
    review_mode: Literal["blind_calibration", "assisted_review", "assisted_adjudication"] = "assisted_review",
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> ReviewerSubmissionSnapshot:
    return get_submission_snapshot(session_id, user, review_mode=review_mode)


@router.post(
    "/{session_id}/evidence-highlights",
    response_model=ReviewerEvidenceHighlightRecord,
    status_code=status.HTTP_201_CREATED,
)
def create_reviewer_evidence_highlight(
    session_id: UUID,
    payload: ReviewerEvidenceHighlightCreateRequest,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> ReviewerEvidenceHighlightRecord:
    return add_reviewer_evidence_highlight(session_id, payload, user)


@router.post("/{session_id}/reviews", response_model=SubmissionReviewRecord, status_code=status.HTTP_201_CREATED)
def create_submission_review(
    session_id: UUID,
    payload: SubmissionReviewCreateRequest,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> SubmissionReviewRecord:
    return submit_review(session_id, payload, user)


@router.post(
    "/{session_id}/adjudications",
    response_model=CalibrationAdjudicationRecord,
    status_code=status.HTTP_201_CREATED,
)
def create_calibration_adjudication(
    session_id: UUID,
    payload: CalibrationAdjudicationCreateRequest,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> CalibrationAdjudicationRecord:
    return submit_calibration_adjudication(session_id, payload, user)
