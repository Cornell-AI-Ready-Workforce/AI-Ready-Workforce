from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.api.deps import require_roles
from app.core.security import UserContext
from app.schemas.contracts import CalibrationSnapshot, AssessmentCalibrationSampleStatus
from app.services.calibration_sample import (
    DEFAULT_MIN_RATERS_PER_SESSION,
    DEFAULT_MIN_SESSIONS,
    evaluate_calibration_sample,
)
from app.repositories.store import store
from app.services.submission_reviews import get_calibration_snapshot

router = APIRouter(prefix="/v1/calibration", tags=["calibration"])


@router.get("/cohorts/{cohort_id}", response_model=CalibrationSnapshot)
def get_calibration_cohort(
    cohort_id: str,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> CalibrationSnapshot:
    return get_calibration_snapshot(cohort_id, user)


@router.get("/assessment-sample-status", response_model=AssessmentCalibrationSampleStatus)
def get_calibration_sample_status(
    min_sessions: int = Query(DEFAULT_MIN_SESSIONS, ge=1),
    min_raters_per_session: int = Query(DEFAULT_MIN_RATERS_PER_SESSION, ge=1),
    task_family_id: UUID | None = Query(default=None),
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> AssessmentCalibrationSampleStatus:
    return evaluate_calibration_sample(
        store,
        tenant_id=user.tenant_id,
        min_sessions=min_sessions,
        min_raters_per_session=min_raters_per_session,
        task_family_id=task_family_id,
    )
