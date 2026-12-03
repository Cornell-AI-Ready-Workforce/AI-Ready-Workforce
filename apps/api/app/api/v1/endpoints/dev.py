from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, status

from app.core.config import get_settings
from app.core.rate_limit import (
    DEV_PORTAL_RATE_LIMIT,
    RATE_LIMIT_WINDOW_SECONDS,
    rate_limit,
)
from app.schemas.identity import (
    DevBootstrapOrgRequest,
    DevBootstrapOrgResponse,
    DevOrganizationCleanupRequest,
    DevOrganizationCleanupResponse,
    DevOrganizationListResponse,
    DevLoginAsRequest,
    DevLoginAsResponse,
)
from app.services.dev_org_cleanup import DevOrgCleanupError, cleanup_dev_organizations
from app.services.dev_organizations import bootstrap_org, list_organizations_with_members
from app.services.org_directory import issue_dev_login

def _require_dev_portal_enabled() -> None:
    """Phase 2B.2 — block all /v1/dev/* routes when the dev portal is off.

    Production deploys set ``AIW_DEV_PORTAL_ENABLED=false`` once SSO
    is the primary auth path; the dev-only bootstrap / login-as endpoints
    must then disappear from the API surface.
    """
    if not get_settings().dev_portal_enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Not Found"
        )


router = APIRouter(
    prefix="/v1/dev",
    tags=["dev"],
    dependencies=[
        Depends(_require_dev_portal_enabled),
        Depends(
            rate_limit(
                "dev_portal",
                limit=DEV_PORTAL_RATE_LIMIT,
                window_seconds=RATE_LIMIT_WINDOW_SECONDS,
            )
        ),
    ],
)


def _require_bootstrap_token(x_bootstrap_token: str | None) -> None:
    settings = get_settings()
    if x_bootstrap_token != settings.auth_bootstrap_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bootstrap token")


@router.get("/organizations", response_model=DevOrganizationListResponse)
def get_dev_organizations(
    x_bootstrap_token: str | None = Header(default=None, alias="X-Bootstrap-Token"),
) -> DevOrganizationListResponse:
    _require_bootstrap_token(x_bootstrap_token)
    return list_organizations_with_members()


@router.post("/bootstrap-org", response_model=DevBootstrapOrgResponse, status_code=status.HTTP_201_CREATED)
def create_dev_organization(
    payload: DevBootstrapOrgRequest,
    x_bootstrap_token: str | None = Header(default=None, alias="X-Bootstrap-Token"),
) -> DevBootstrapOrgResponse:
    _require_bootstrap_token(x_bootstrap_token)
    return bootstrap_org(
        name=payload.name,
        slug=payload.slug,
        admin_email=payload.admin_email,
        hiring_manager_email=payload.hiring_manager_email,
        hiring_specialist_email=payload.hiring_specialist_email,
    )


@router.post("/organizations/cleanup", response_model=DevOrganizationCleanupResponse)
def cleanup_dev_organization_records(
    payload: DevOrganizationCleanupRequest,
    x_bootstrap_token: str | None = Header(default=None, alias="X-Bootstrap-Token"),
) -> DevOrganizationCleanupResponse:
    _require_bootstrap_token(x_bootstrap_token)
    try:
        result = cleanup_dev_organizations(dry_run=payload.dry_run)
    except DevOrgCleanupError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return DevOrganizationCleanupResponse(**result.__dict__)


@router.post("/login-as", response_model=DevLoginAsResponse)
def login_as_dev_member(
    payload: DevLoginAsRequest,
    x_bootstrap_token: str | None = Header(default=None, alias="X-Bootstrap-Token"),
) -> DevLoginAsResponse:
    _require_bootstrap_token(x_bootstrap_token)
    return issue_dev_login(org_slug=payload.org_slug, user_id=payload.user_id)
