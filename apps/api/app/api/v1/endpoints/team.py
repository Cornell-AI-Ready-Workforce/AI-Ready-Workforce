from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.deps import require_roles
from app.core.rate_limit import (
    EMAIL_SEND_RATE_LIMIT,
    ORG_INVITE_ACCEPT_RATE_LIMIT,
    RATE_LIMIT_WINDOW_SECONDS,
    rate_limit,
)
from app.core.request_context import get_request_id
from app.core.security import ADMIN_ROLE, STAFF_ROLES, UserContext
from app.schemas.email import (
    EmailDelivery,
    EmailOperatorErrorResponse,
)
from app.schemas.common import (
    ErrorResponse,
)
from app.schemas.identity import (
    PendingInvite,
    PendingInviteListResponse,
    TeamInviteAcceptRequest,
    TeamInviteAcceptResponse,
    TeamInviteCreateRequest,
    TeamInviteCreateResponse,
    TeamMember,
    TeamMemberListResponse,
    TeamMemberUpdateRequest,
)
from app.services.assessment_invites import (
    InviteDeliveryConfigError,
    email_provider_audit_label,
)
from app.repositories.audit import audit
from app.services.email_operator_errors import (
    log_email_delivery_configuration_failure,
    log_email_delivery_failure_audit_failure,
    log_email_delivery_success_audit_failure,
    log_email_message_render_failure,
    public_email_delivery_error,
    public_email_message_render_error,
)
from app.services.email_templates import EmailTemplateError
from app.services.org_directory import (
    accept_team_invite,
    create_invite,
    list_pending_invites,
    list_team_members,
    send_org_invite,
)
from app.services.team_member_update import update_team_member
from app.services.org_invite_revoke import revoke_invite

router = APIRouter(prefix="/v1/team", tags=["team"])


@router.post(
    "/invites/accept",
    response_model=TeamInviteAcceptResponse,
    dependencies=[
        Depends(
            rate_limit(
                "org_invite_accept",
                limit=ORG_INVITE_ACCEPT_RATE_LIMIT,
                window_seconds=RATE_LIMIT_WINDOW_SECONDS,
            )
        )
    ],
)
def accept_invite(
    payload: TeamInviteAcceptRequest,
) -> TeamInviteAcceptResponse:
    return accept_team_invite(
        invite_token=payload.invite_token,
        display_name=payload.display_name,
    )


@router.get("/members", response_model=TeamMemberListResponse)
def get_team_members(
    user: UserContext = Depends(require_roles(*STAFF_ROLES)),
) -> TeamMemberListResponse:
    return TeamMemberListResponse(items=list_team_members(user.organization_id))


@router.patch("/members/{membership_id}", response_model=TeamMember)
def patch_team_member(
    membership_id: str,
    payload: TeamMemberUpdateRequest,
    user: UserContext = Depends(require_roles(ADMIN_ROLE)),
) -> TeamMember:
    return update_team_member(
        organization_id=user.organization_id,
        membership_id=membership_id,
        actor_user_id=user.user_id,
        role=payload.role,
        is_active=payload.is_active,
    )


@router.get("/invites", response_model=PendingInviteListResponse)
def get_pending_invites(
    user: UserContext = Depends(require_roles(ADMIN_ROLE)),
) -> PendingInviteListResponse:
    return PendingInviteListResponse(items=list_pending_invites(user.organization_id))


@router.post(
    "/invites",
    response_model=TeamInviteCreateResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        status.HTTP_409_CONFLICT: {
            "model": ErrorResponse,
            "description": "A non-expired pending invite already exists",
        }
    },
)
def post_team_invite(
    payload: TeamInviteCreateRequest,
    user: UserContext = Depends(require_roles(ADMIN_ROLE)),
) -> TeamInviteCreateResponse:
    return create_invite(
        organization_id=user.organization_id,
        email=payload.email,
        role=payload.role,
        invited_by_user_id=user.user_id,
    )


@router.post(
    "/invites/{invite_id}/send",
    response_model=EmailDelivery,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": EmailOperatorErrorResponse,
            "description": "Email delivery is unavailable",
        }
    },
    dependencies=[
        Depends(
            rate_limit(
                "email_send",
                limit=EMAIL_SEND_RATE_LIMIT,
                window_seconds=RATE_LIMIT_WINDOW_SECONDS,
            )
        )
    ],
)
def send_team_invite(
    invite_id: str,
    user: UserContext = Depends(require_roles(ADMIN_ROLE)),
) -> EmailDelivery:
    try:
        delivery = send_org_invite(invite_id=invite_id, user=user)
    except InviteDeliveryConfigError as exc:
        log_email_delivery_configuration_failure(
            exc,
            tenant_id=user.tenant_id,
            operation="send_invite",
            resource_type="org_invite",
            resource_id=invite_id,
        )
        try:
            audit(
                user,
                "send_invite_failed",
                "org_invite",
                invite_id,
                {
                    "provider": email_provider_audit_label(),
                    "error_class": exc.error_class,
                },
            )
        except Exception as audit_exc:
            log_email_delivery_failure_audit_failure(
                audit_exc,
                tenant_id=user.tenant_id,
                operation="send_invite_failed",
                resource_type="org_invite",
                resource_id=invite_id,
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=public_email_delivery_error(),
        ) from exc
    except EmailTemplateError as exc:
        log_email_message_render_failure(
            exc,
            tenant_id=user.tenant_id,
            operation="send_invite",
            resource_type="org_invite",
            resource_id=invite_id,
        )
        try:
            audit(
                user,
                "send_invite_failed",
                "org_invite",
                invite_id,
                {
                    "provider": email_provider_audit_label(),
                    "error_class": type(exc).__name__,
                },
            )
        except Exception as audit_exc:
            log_email_delivery_failure_audit_failure(
                audit_exc,
                tenant_id=user.tenant_id,
                operation="send_invite_failed",
                resource_type="org_invite",
                resource_id=invite_id,
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=public_email_message_render_error(),
        ) from exc
    try:
        audit(
            user,
            "send_invite",
            "email_delivery",
            str(delivery.id),
            {
                "provider": email_provider_audit_label(),
                "kind": delivery.kind,
                "status": delivery.status,
                "org_invite_id": invite_id,
                "job_id": str(delivery.job_id),
            },
        )
    except Exception as audit_exc:
        log_email_delivery_success_audit_failure(
            audit_exc,
            tenant_id=user.tenant_id,
            operation="send_invite",
            resource_type="email_delivery",
            resource_id=str(delivery.id),
            request_id=get_request_id(),
            job_id=str(delivery.job_id),
            delivery_id=str(delivery.id),
        )
    return delivery


@router.post("/invites/{invite_id}/revoke", response_model=PendingInvite)
def revoke_team_invite(
    invite_id: str,
    user: UserContext = Depends(require_roles(ADMIN_ROLE)),
) -> PendingInvite:
    invite, revoked_now = revoke_invite(
        organization_id=user.organization_id,
        invite_id=invite_id,
    )
    if revoked_now:
        # The invite row has no revoked_by column; audit() records only the role.
        audit(user, "revoke_invite", "org_invite", invite_id, {"actor_id": user.user_id})
    return invite
