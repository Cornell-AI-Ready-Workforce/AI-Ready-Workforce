from __future__ import annotations

import secrets
import hashlib
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.core.config import get_settings
from app.core.runtime_mode import is_production
from app.core.principal_context import PrincipalContext, with_principal
from app.core.rate_limit import (
    AUTH_TOKEN_RATE_LIMIT,
    RATE_LIMIT_WINDOW_SECONDS,
    assessment_public_rate_limit,
    rate_limit,
)
from app.core.security import (
    ALLOWED_ROLES,
    CANDIDATE_ROLE,
    STAFF_ROLES,
    UserContext,
    issue_access_token,
    issue_platform_operator_token,
)
from app.api.deps import require_roles
from app.db.session import SessionLocal
from app.models.identity import MembershipModel, UserModel
from app.models.organizations import OrganizationModel
from app.schemas.identity import (
    AuthTokenRequest,
    AuthTokenResponse,
    CurrentUserSession,
    PlatformOperatorTokenRequest,
)
from app.schemas.assessments import (
    AssessmentLaunchRequest,
)
from app.services.assessment_runs_lifecycle import launch_assessment_session
from app.services.org_portal import require_active_organization
from app.services.org_directory import (
    OrganizationMissingError,
    ensure_organization,
    get_organization,
    session_from_user_context,
)
from app.repositories.organization_lookup import (
    slug_for_organization_id,
)
from app.repositories.store import store

router = APIRouter(prefix="/v1/auth", tags=["auth"])


@router.post(
    "/token",
    response_model=AuthTokenResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        Depends(
            rate_limit(
                "auth_token",
                limit=AUTH_TOKEN_RATE_LIMIT,
                window_seconds=RATE_LIMIT_WINDOW_SECONDS,
            )
        )
    ],
)
def issue_token(
    payload: AuthTokenRequest,
    x_bootstrap_token: str | None = Header(default=None, alias="X-Bootstrap-Token"),
) -> AuthTokenResponse:
    settings = get_settings()
    if not settings.bootstrap_auth_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    if is_production(settings.runtime_env):
        raise HTTPException(403, "Bootstrap authentication is unavailable in production; use staff sign-in or SSO")
    if x_bootstrap_token != settings.auth_bootstrap_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bootstrap token")

    if payload.role not in ALLOWED_ROLES:
        raise HTTPException(400, "Unknown role")
    token_args = dict(
        role=payload.role, user_id=payload.user_id, organization_id=payload.tenant_id,
        expires_in_seconds=payload.expires_in_seconds,
    )
    if payload.role == CANDIDATE_ROLE:
        issued = issue_access_token(**token_args)
    else:
        try:
            org = get_organization(payload.tenant_id)
        except OrganizationMissingError:
            org = ensure_organization(payload.tenant_id)
        with with_principal(PrincipalContext(
            tenant_id=org.organization_id, user_id="bootstrap", actor_type="dev_bootstrap",
        )), SessionLocal.begin() as db:
            # Serialize retries, then preserve the membership-before-user auth lock order.
            locked_org = db.scalar(select(OrganizationModel).where(OrganizationModel.id == org.organization_id).with_for_update())
            require_active_organization(locked_org, 403)
            members = db.scalars(select(MembershipModel).where(
                MembershipModel.organization_id == org.organization_id,
                MembershipModel.user_id == payload.user_id,
            ).order_by(MembershipModel.id).with_for_update()).all()
            if any(member.role != payload.role for member in members):
                raise HTTPException(409, "Bootstrap cannot change an existing membership role; request its current role")
            if any(not member.is_active for member in members):
                raise HTTPException(409, "Bootstrap cannot enable a disabled membership; use an active staff account")
            member = members[0] if members else None
            db.execute(insert(UserModel).values(
                id=payload.user_id,
                email=f"{hashlib.sha256(payload.user_id.encode()).hexdigest()}@bootstrap.invalid",
                display_name=payload.user_id, is_active=True,
            ).on_conflict_do_nothing(index_elements=[UserModel.id]))
            user = db.scalar(select(UserModel).where(UserModel.id == payload.user_id).with_for_update())
            if not user.is_active:
                raise HTTPException(409, "Bootstrap cannot enable an inactive user; use an active staff account")
            if member is None:
                member = MembershipModel(
                    id=str(uuid4()), organization_id=org.organization_id, user_id=user.id,
                    role=payload.role, is_active=True,
                )
                db.add(member)
            db.flush()
            store.audit_logs.append_in_session(db, {
                "tenant_id": org.organization_id, "actor_role": payload.role,
                "action": "bootstrap_staff_token", "resource_type": "membership", "resource_id": member.id,
                "metadata": {"actor_type": "dev_bootstrap"},
            })
            issued = issue_access_token(
                **token_args, org_slug=org.slug, membership_id=member.id,
                auth_version=member.auth_version, auth_method="bootstrap",
            )
    return AuthTokenResponse(
        access_token=issued.access_token,
        token_type=issued.token_type,
        expires_at=issued.expires_at,
        kid=issued.kid,
    )


@router.post(
    "/operator-token",
    response_model=AuthTokenResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        Depends(
            rate_limit(
                "platform_operator_token",
                limit=AUTH_TOKEN_RATE_LIMIT,
                window_seconds=RATE_LIMIT_WINDOW_SECONDS,
            )
        )
    ],
)
def issue_operator_token(
    payload: PlatformOperatorTokenRequest,
) -> AuthTokenResponse:
    settings = get_settings()
    configured_password = settings.platform_operator_password
    if not configured_password or not settings.platform_operator_emails:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not Found",
        )
    password_matches = secrets.compare_digest(
        payload.password.get_secret_value(),
        configured_password,
    )
    email_allowed = (
        settings.is_platform_operator_email_domain(payload.email)
        and payload.email in settings.platform_operator_emails
    )
    if not password_matches or not email_allowed:
        from app.db.platform_operator_audit import (
            append_platform_operator_audit,
        )

        append_platform_operator_audit(
            actor_subject="unauthenticated",
            action="operator_token_mint",
            outcome="denied",
            request_id=str(uuid4()),
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid operator credentials",
        )

    issued = issue_platform_operator_token(
        subject=payload.email,
        expires_in_seconds=payload.expires_in_seconds,
    )
    return AuthTokenResponse(
        access_token=issued.access_token,
        token_type=issued.token_type,
        expires_at=issued.expires_at,
        kid=issued.kid,
    )


@router.post(
    "/candidate-session-token",
    response_model=AuthTokenResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        Depends(
            rate_limit(
                "candidate_session_token",
                limit=assessment_public_rate_limit,
                window_seconds=RATE_LIMIT_WINDOW_SECONDS,
            )
        )
    ],
)
def issue_candidate_session_token(
    payload: AssessmentLaunchRequest,
) -> AuthTokenResponse:
    try:
        launch, _created = launch_assessment_session(token=payload.token)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="This assessment link has expired or been used, please request a new link.",
                headers={"WWW-Authenticate": "Bearer"},
            ) from exc
        raise

    issued = issue_access_token(
        role=CANDIDATE_ROLE,
        user_id=launch.candidate_id,
        organization_id=launch.organization_id,
        org_slug=slug_for_organization_id(launch.organization_id),
        expires_in_seconds=get_settings().candidate_session_token_ttl_seconds,
    )
    return AuthTokenResponse(
        access_token=issued.access_token,
        token_type=issued.token_type,
        expires_at=issued.expires_at,
        kid=issued.kid,
    )


@router.get("/session", response_model=CurrentUserSession)
def get_current_session(
    user: UserContext = Depends(require_roles(*STAFF_ROLES, "org_admin", "org_staff", CANDIDATE_ROLE)),
) -> CurrentUserSession:
    return session_from_user_context(user)
