from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from app.schemas.contracts import ReviewerDimensionScore, SubmissionReviewRecord
from app.repositories.store import store

DEFAULT_COHORT_ID = "default"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def ensure_default_cohort(tenant_id: str) -> dict[str, Any]:
    for payload in store.calibration_cohorts.values_where(tenant_id=tenant_id, cohort_id=DEFAULT_COHORT_ID):
        if payload.get("tenant_id") == tenant_id and payload.get("cohort_id") == DEFAULT_COHORT_ID:
            return payload
    cohort_id = uuid4()
    payload = {
        "id": str(cohort_id),
        "tenant_id": tenant_id,
        "cohort_id": DEFAULT_COHORT_ID,
        "label": "Default calibration cohort",
        "case_id": None,
        "created_at": _now().isoformat(),
        "updated_at": _now().isoformat(),
    }
    store.calibration_cohorts[cohort_id] = payload
    return payload


def record_submission_calibration(
    *,
    tenant_id: str,
    session_id: UUID,
    review: SubmissionReviewRecord,
    dimension_scores: list[ReviewerDimensionScore],
) -> dict[str, Any]:
    cohort = ensure_default_cohort(tenant_id)
    calibration_score_id = uuid4()
    payload = {
        "id": str(calibration_score_id),
        "tenant_id": tenant_id,
        "cohort_id": DEFAULT_COHORT_ID,
        "session_id": str(session_id),
        "review_id": str(review.id),
        "reviewer_id": review.reviewer_id,
        "review_mode": review.review_mode,
        "blindness_receipt": (
            review.blindness_receipt.model_dump(mode="json")
            if review.blindness_receipt is not None
            else None
        ),
        "composite_score": review.composite_score,
        "dimension_scores": [item.model_dump(mode="json") for item in dimension_scores],
        "created_at": _now().isoformat(),
    }
    store.calibration_scores[calibration_score_id] = payload
    return {**payload, "calibration_cohort_id": cohort["cohort_id"]}


def get_calibration_record_for_session(session_id: UUID | str, *, tenant_id: str) -> dict[str, Any] | None:
    for payload in store.calibration_scores.values_where(tenant_id=tenant_id, session_id=str(session_id)):
        if payload.get("tenant_id") == tenant_id and str(payload.get("session_id")) == str(session_id):
            return payload
    return None
