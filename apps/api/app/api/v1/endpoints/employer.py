from uuid import UUID
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import require_roles
from app.core.security import UserContext
from app.schemas.contracts import (
    EmployerCandidateListResponse,
    EmployerCohortDashboardResponse,
    EmployerReportDetailResponse,
    EmployerReviewQueueResponse,
)
from app.services import employer_read_models

router = APIRouter(prefix="/v1/employer", tags=["employer"])

HiringUser = Annotated[
    UserContext,
    Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
]


@router.get("/review-queue", response_model=EmployerReviewQueueResponse)
def get_review_queue(user: HiringUser) -> EmployerReviewQueueResponse:
    return employer_read_models.review_queue(user.tenant_id, current_user_id=user.user_id)


@router.get("/candidates", response_model=EmployerCandidateListResponse)
def get_candidates(user: HiringUser) -> EmployerCandidateListResponse:
    return employer_read_models.candidates_index(user.tenant_id)


@router.get("/reports/{session_id}", response_model=EmployerReportDetailResponse)
def get_report_detail(session_id: UUID, user: HiringUser) -> EmployerReportDetailResponse:
    return employer_read_models.report_detail(user.tenant_id, session_id)


@router.get("/cohorts", response_model=EmployerCohortDashboardResponse)
def get_cohorts(user: HiringUser) -> EmployerCohortDashboardResponse:
    return employer_read_models.cohorts_dashboard(user.tenant_id)
