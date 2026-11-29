from __future__ import annotations

from contextlib import contextmanager
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BeforeValidator

from app.api.deps import require_platform_operator
from app.api.research_export_response import download_research_export
from app.api.v1.endpoints.scenario_library_bundles import BundleRoute
from app.core.principal_context import PlatformOperatorContext
from app.core.security import get_platform_operator_context
from app.db.router import TenantRoutingError
from app.schemas.contracts import (
    AssessmentRunListResponse,
)
from app.schemas.operator import (
    OperatorOrganizationActivityRead,
    OperatorSpendResponse,
    OperatorTenantFanoutResponse,
    OperatorTenantRead,
)
from app.services.platform_operator_spend import (
    OperatorSpendUnavailableError,
    build_operator_spend_rollup,
)
from app.services.platform_operator_reads import (
    OperatorOrganizationNotFoundError,
    fan_out_operator_tenant_reads,
    read_operator_organization,
    read_operator_organization_activity,
)
from app.services.platform_operator_exports import (
    OperatorCandidateDataExportUnavailableError,
    build_operator_candidate_data_export,
)
from app.db.platform_operator_audit import append_platform_operator_audit
from app.services.platform_operator_research_exports import (
    OperatorResearchExportUnavailableError,
    OperatorResearchOrganizationNotFoundError,
    operator_research_export_scope,
    list_operator_assessment_runs,
)
from app.services.research_export_jobs import (
    ResearchExportAccepted,
    ResearchExportJobStatus,
    ResearchExportKind,
    research_export_job_status,
    submit_research_export,
)
from app.schemas.score_versions import (
    ScoreVersionBundle, ScoreVersionImportRefusedResponse, ScoreVersionImportResponse,
)
from app.services.score_version_import import import_versions


router = APIRouter(prefix="/v1/operator", tags=["operator"])

_RESEARCH_EXPORT_RESPONSES: dict[int | str, dict[str, Any]] = {
    status.HTTP_200_OK: {
        "description": "Checksummed research export ZIP",
        "content": {
            "application/zip": {
                "schema": {"type": "string", "format": "binary"},
            }
        },
        "headers": {
            "X-Export-Sha256": {
                "description": "Lowercase hexadecimal SHA-256 of the ZIP body",
                "schema": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
            }
        },
    },
    status.HTTP_404_NOT_FOUND: {"description": "Organization or assessment run not found"},
    status.HTTP_409_CONFLICT: {
        "description": "research_export_not_ready"
    },
    status.HTTP_410_GONE: {"description": "research_export_expired"},
    status.HTTP_503_SERVICE_UNAVAILABLE: {
        "description": "research_export_storage_unavailable"
    },
}


@router.get("/session")
def get_operator_session(
    operator: PlatformOperatorContext = Depends(
        require_platform_operator(action="operator_session_read")
    ),
) -> dict[str, str]:
    return {
        "subject": operator.subject,
        "actor_type": operator.actor_type,
    }


@router.get(
    "/organizations",
    response_model=OperatorTenantFanoutResponse,
)
def get_operator_organizations(
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=100),
    include_archived: bool = Query(default=False),
    operator: PlatformOperatorContext = Depends(
        require_platform_operator(action="operator_organizations_read")
    ),
) -> OperatorTenantFanoutResponse:
    return fan_out_operator_tenant_reads(
        operator=operator,
        offset=offset,
        limit=limit,
        include_archived=include_archived,
    )


@router.get(
    "/organizations/{organization_id}",
    response_model=OperatorTenantRead,
)
def get_operator_organization(
    organization_id: str,
    operator: PlatformOperatorContext = Depends(
        require_platform_operator(action="operator_organization_read")
    ),
) -> OperatorTenantRead:
    try:
        return read_operator_organization(
            operator=operator,
            organization_id=organization_id,
        )
    except OperatorOrganizationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found.",
        ) from exc


@router.get(
    "/organizations/{organization_id}/activity",
    response_model=OperatorOrganizationActivityRead,
)
def get_operator_organization_activity(
    organization_id: str,
    operator: PlatformOperatorContext = Depends(
        require_platform_operator(action="operator_organization_activity_access")
    ),
) -> OperatorOrganizationActivityRead:
    try:
        return read_operator_organization_activity(
            operator=operator,
            organization_id=organization_id,
        )
    except OperatorOrganizationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found.",
        ) from exc


@router.get(
    "/organizations/{organization_id}/assessment-runs",
    response_model=AssessmentRunListResponse,
)
def get_operator_assessment_runs(
    organization_id: str,
    operator: PlatformOperatorContext = Depends(get_platform_operator_context),
) -> AssessmentRunListResponse:
    try:
        return list_operator_assessment_runs(
            operator=operator,
            organization_id=organization_id,
        )
    except OperatorResearchOrganizationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found.",
        ) from exc
    except OperatorResearchExportUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Assessment runs are temporarily unavailable.",
        ) from exc


ResearchExportOperator = Annotated[PlatformOperatorContext, Depends(get_platform_operator_context)]


@router.post(
    "/organizations/{organization_id}/assessment-runs/{run_id}/research-export/{kind}", status_code=202,
    responses={code: _RESEARCH_EXPORT_RESPONSES[code] for code in (404, 503)},
)
def post_operator_research_export(
    organization_id: str, run_id: UUID, kind: ResearchExportKind, operator: ResearchExportOperator,
) -> ResearchExportAccepted:
    with _research_export_scope(operator, organization_id, "operator_research_export_submit") as user:
        return submit_research_export(run_id=run_id, kind=kind, user=user)


@router.get(
    "/organizations/{organization_id}/assessment-runs/{run_id}/research-export/jobs/{job_id}",
    responses={
        404: {"description": "Organization not found. Research export not found."},
        503: {"description": "Research export is temporarily unavailable."},
    },
)
def get_operator_research_export_job(
    organization_id: str, run_id: UUID, job_id: UUID, operator: ResearchExportOperator,
) -> ResearchExportJobStatus:
    with _research_export_scope(operator, organization_id, "operator_research_export_status") as user:
        return research_export_job_status(tenant_id=user.tenant_id, run_id=run_id, job_id=job_id)


@router.get(
    "/organizations/{organization_id}/assessment-runs/{run_id}/research-export/jobs/{job_id}/download",
    response_class=Response,
    responses=_RESEARCH_EXPORT_RESPONSES,
)
def get_operator_research_export_download(
    organization_id: str, run_id: UUID, job_id: UUID, operator: ResearchExportOperator,
) -> Response:
    response = None
    try:
        with _research_export_scope(operator, organization_id, "operator_research_export_download") as user:
            response = download_research_export(tenant_id=user.tenant_id, run_id=run_id, job_id=job_id)
    except BaseException:
        if response is not None:
            response.archive.close()
        raise
    return response


def import_score_versions(
    organization_id: str, bundle: ScoreVersionBundle, operator: ResearchExportOperator,
    dry_run: Annotated[bool, Query()],
) -> ScoreVersionImportResponse:
    """Check one chunk of lab score versions and store them as versions that are never served.

    A dry run writes nothing. A real run writes nothing when a session is refused or conflicts.
    """
    try:
        with operator_research_export_scope(
            operator=operator, organization_id=organization_id, action="operator_score_version_import",
        ) as user:
            return import_versions(tenant_id=user.tenant_id, bundle=bundle, dry_run=dry_run)
    except OperatorResearchOrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Organization not found.") from exc
    except TenantRoutingError as exc:
        raise HTTPException(status_code=503, detail="Score versions are temporarily unavailable.") from exc


# BundleRoute refuses a body over 2 MB (bundle_too_large) or not UTF-8 (bundle_not_utf8) before parsing.
router.add_api_route(
    "/organizations/{organization_id}/score-versions/import", import_score_versions, methods=["POST"],
    route_class_override=BundleRoute,
    responses={
        404: {"description": "Organization not found."},
        409: {"model": ScoreVersionImportRefusedResponse,
              "description": "score_version_import_refused: a session is refused or conflicts; nothing was written."},
        413: {"description": "bundle_too_large"},
        422: {"description": "A bundle-level score_version_* code, or bundle_not_utf8."},
        503: {"description": "Score versions are temporarily unavailable."},
    },
)


@contextmanager
def _research_export_scope(operator: PlatformOperatorContext, organization_id: str, action: str):
    try:
        with operator_research_export_scope(operator=operator, organization_id=organization_id, action=action) as user:
            yield user
    except OperatorResearchOrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Organization not found.") from exc
    except TenantRoutingError as exc:
        raise HTTPException(status_code=503, detail="Research export is temporarily unavailable.") from exc


@router.get("/spend", response_model=OperatorSpendResponse)
def get_operator_spend(
    days: Annotated[Literal[7, 30, 90], BeforeValidator(int)] = 30,
    operator: PlatformOperatorContext = Depends(
        require_platform_operator(action="operator_spend_read")
    ),
) -> OperatorSpendResponse:
    try:
        return build_operator_spend_rollup(operator=operator, days=days)
    except OperatorSpendUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Operator spend data is temporarily unavailable.",
        ) from exc


@router.get("/candidate-data.zip", response_class=Response)
def export_operator_candidate_data(
    operator: PlatformOperatorContext = Depends(get_platform_operator_context),
) -> Response:
    try:
        body = build_operator_candidate_data_export(operator=operator)
    except OperatorCandidateDataExportUnavailableError as exc:
        append_platform_operator_audit(
            actor_subject=operator.subject,
            action="operator_candidate_data_export",
            outcome="error",
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Candidate data export is temporarily unavailable. Retry "
                "the request or contact support."
            ),
        ) from exc
    append_platform_operator_audit(
        actor_subject=operator.subject,
        action="operator_candidate_data_export",
        outcome="success",
    )
    return Response(
        content=body,
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="aiw-candidate-data.zip"',
            "Cache-Control": "private, no-store, max-age=0",
        },
    )
