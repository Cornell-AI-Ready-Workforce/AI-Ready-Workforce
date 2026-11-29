from uuid import UUID
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import require_roles
from app.core.security import UserContext
from app.schemas.contracts import (
    EmployerAnchorDetailResponse,
    EmployerCandidateListResponse,
    EmployerCaseDetailResponse,
    EmployerCaseListResponse,
    EmployerCohortDashboardResponse,
    EmployerDashboardResponse,
    EmployerReportDetailResponse,
    EmployerReportListResponse,
    EmployerReviewQueueResponse,
    EmployerWorkspaceSettingsResponse,
)
from app.schemas.employer_reviewer_profile import EmployerReviewerProfileResponse
from app.services import employer_read_models

router = APIRouter(prefix="/v1/employer", tags=["employer"])

StaffUser = Annotated[
    UserContext,
    Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "developer")),
]
HiringUser = Annotated[
    UserContext,
    Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
]


@router.get("/dashboard", response_model=EmployerDashboardResponse)
def get_dashboard(user: StaffUser) -> EmployerDashboardResponse:
    return employer_read_models.dashboard(user.tenant_id)


@router.get("/cases", response_model=EmployerCaseListResponse)
def get_cases(user: StaffUser) -> EmployerCaseListResponse:
    return employer_read_models.cases_index(user.tenant_id)


@router.get("/cases/{case_id}", response_model=EmployerCaseDetailResponse)
def get_case_detail(case_id: UUID, user: StaffUser) -> EmployerCaseDetailResponse:
    return employer_read_models.case_detail(user.tenant_id, case_id)


@router.get("/review-queue", response_model=EmployerReviewQueueResponse)
def get_review_queue(user: HiringUser) -> EmployerReviewQueueResponse:
    return employer_read_models.review_queue(user.tenant_id, current_user_id=user.user_id)


@router.get("/candidates", response_model=EmployerCandidateListResponse)
def get_candidates(user: HiringUser) -> EmployerCandidateListResponse:
    return employer_read_models.candidates_index(user.tenant_id)


@router.get("/reports", response_model=EmployerReportListResponse)
def get_reports(user: HiringUser) -> EmployerReportListResponse:
    return employer_read_models.reports_index(user.tenant_id)


@router.get("/reports/{session_id}", response_model=EmployerReportDetailResponse)
def get_report_detail(session_id: UUID, user: HiringUser) -> EmployerReportDetailResponse:
    return employer_read_models.report_detail(user.tenant_id, session_id)


@router.get("/cohorts", response_model=EmployerCohortDashboardResponse)
def get_cohorts(user: HiringUser) -> EmployerCohortDashboardResponse:
    return employer_read_models.cohorts_dashboard(user.tenant_id)


@router.get("/reviewers/{reviewer_id}", response_model=EmployerReviewerProfileResponse)
def get_reviewer_profile(reviewer_id: str, user: HiringUser) -> EmployerReviewerProfileResponse:
    return employer_read_models.reviewer_profile(user.tenant_id, reviewer_id)


@router.get("/anchors/{anchor_id}", response_model=EmployerAnchorDetailResponse)
def get_anchor_detail(anchor_id: str, user: HiringUser) -> EmployerAnchorDetailResponse:
    return employer_read_models.anchor_detail(user.tenant_id, anchor_id)


@router.get("/workspace-settings", response_model=EmployerWorkspaceSettingsResponse)
def get_workspace_settings(user: StaffUser) -> EmployerWorkspaceSettingsResponse:
    return employer_read_models.workspace_settings(user.tenant_id, user.role)
