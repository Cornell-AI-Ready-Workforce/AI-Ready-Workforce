from __future__ import annotations

import logging
import re
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Iterator, Literal
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import select

from app.services.job_errors import job_error_detail
from app.core.principal_context import (
    PrincipalContext,
    get_current_principal,
    with_principal,
)
from app.db.session import SessionLocal
from app.models.identity import (
    MembershipModel,
    OrgInviteModel,
    UserModel,
)
from app.models.organizations import (
    OrganizationModel,
    TenantConfigModel,
)
from app.schemas.identity import (
    CurrentUserSession,
    DevBootstrapOrgResponse,
    DevLoginAsResponse,
    DevOrganizationListResponse,
    DevOrganizationSummary,
    OrganizationRecord,
    PendingInvite,
    TeamInviteCreateResponse,
    TeamInviteAcceptResponse,
    TeamMember,
)
from app.schemas.email import (
    EmailDelivery,
)
from app.schemas.tenancy import (
    TenantBranding,
    TenantConfig,
)
from app.services.assessment_invites import (
    InviteDeliveryConfig,
    build_org_invite_message,
    ensure_invite_delivery_routing_supported,
)
from app.services.org_invite_tokens import (
    ORG_INVITE_TOKEN_PLACEHOLDER,
    derive_org_invite_token,
    hash_org_invite_token,
)
from app.repositories.store import store

from app.repositories.organization_lookup import (
    _slugify,
    slug_for_organization_id,
)

if TYPE_CHECKING:
    from app.core.security import UserContext

STAFF_ROLES = {"admin", "hiring_manager", "hiring_specialist", "developer"}
ORG_INVITE_TTL = timedelta(days=14)
PENDING_INVITE_EXISTS_DETAIL = (
    "A pending invite already exists for this email. Use Send invite on the "
    "pending row, or revoke and recreate."
)
logger = logging.getLogger("aiw.org_directory")


class OrganizationProvisioningError(RuntimeError):
    """Raised when organization bootstrap cannot preserve tenant invariants."""


class OrganizationMissingError(RuntimeError):
    """Raised when an organization has not been provisioned."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _expires_at(now: datetime | None = None) -> datetime:
    return (now or _now()) + ORG_INVITE_TTL


def _as_utc(value: object) -> datetime:
    parsed = (
        value
        if isinstance(value, datetime)
        else datetime.fromisoformat(str(value))
    )
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _display_name_from_email(email: str) -> str:
    local = email.split("@", 1)[0].replace(".", " ").replace("_", " ").strip()
    return " ".join(part.capitalize() for part in local.split()) or email


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _require_staff_role(role: str) -> str:
    normalized = role.strip()
    if normalized not in STAFF_ROLES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid staff role")
    return normalized


def _initial_tenant_config(
    tenant_id: str,
    *,
    isolation_tier: Literal["shared", "dedicated"] = "shared",
    branding: TenantBranding | None = None,
) -> TenantConfig:
    now = _now()
    from app.schemas.org_portal import PORTAL_FEATURES
    return TenantConfig(
        portal_features=PORTAL_FEATURES,
        tenant_id=tenant_id,
        config_version=1,
        schema_version="v1",
        status="active",
        isolation_tier=isolation_tier,
        data_residency="us",
        branding=branding or TenantBranding(),
        ai_policy={},
        review_policy={},
        sso_config={},
        integration_config={},
        updated_by_user_id=None,
        created_at=now,
        updated_at=now,
        published_at=None,
    )


@contextmanager
def _organization_provisioning_principal(
    organization_id: str,
) -> Iterator[None]:
    current = get_current_principal()
    if current is None:
        with with_principal(
            PrincipalContext(
                tenant_id=organization_id,
                user_id="organization_bootstrap",
                actor_type="dev_bootstrap",
                roles=("admin",),
            )
        ):
            yield
        return
    if isinstance(current, PrincipalContext) and current.tenant_id == organization_id:
        yield
        return
    raise OrganizationProvisioningError(
        f"organization_provisioning_principal_mismatch:{organization_id}"
    )


def _ensure_organization(
    organization_id: str,
    *,
    slug: str,
    name: str,
    kind: str,
    initial_config: TenantConfig,
) -> OrganizationRecord:
    with _organization_provisioning_principal(organization_id):
        with SessionLocal.begin() as db:
            organization = db.get(OrganizationModel, organization_id)
            config = db.get(TenantConfigModel, organization_id)
            if organization is None and config is None:
                now = _now()
                db.add(
                    OrganizationModel(
                        id=organization_id,
                        slug=slug,
                        name=name,
                        kind=kind,
                        created_at=now,
                        updated_at=now,
                    )
                )
                db.add(TenantConfigModel(**initial_config.model_dump()))
            elif organization is None or config is None:
                raise OrganizationProvisioningError(
                    f"organization_config_state_incomplete:{organization_id}"
                )
            else:
                organization.slug = slug
                organization.name = name
                organization.kind = kind
                organization.updated_at = _now()
    return get_organization(organization_id)


def ensure_organization(
    organization_id: str,
    *,
    slug: str | None = None,
    name: str | None = None,
    kind: str = "customer",
) -> OrganizationRecord:
    return _ensure_organization(
        organization_id,
        slug=slug or slug_for_organization_id(organization_id),
        name=name or organization_id.replace("_", " ").title(),
        kind=kind,
        initial_config=_initial_tenant_config(organization_id),
    )


def ensure_dedicated_organization(
    organization_id: str,
    *,
    slug: str,
    name: str,
) -> OrganizationRecord:
    return _ensure_organization(
        organization_id,
        slug=slug,
        name=name,
        kind="customer",
        initial_config=_initial_tenant_config(
            organization_id,
            isolation_tier="dedicated",
            branding=TenantBranding(display_name=name),
        ),
    )


def get_organization(organization_id: str) -> OrganizationRecord:
    payload = store.organizations.get(organization_id)
    if payload is None:
        raise OrganizationMissingError(f"organization_missing:{organization_id}")
    return OrganizationRecord.model_validate(
        {
            "organization_id": payload["id"],
            "slug": payload["slug"],
            "name": payload["name"],
            "kind": payload.get("kind", "customer"),
            "created_at": payload["created_at"],
            "updated_at": payload["updated_at"],
        }
    )


def get_organization_by_slug(org_slug: str) -> OrganizationRecord | None:
    with SessionLocal() as db:
        organization = db.scalar(
            select(OrganizationModel).where(OrganizationModel.slug == org_slug)
        )
        if organization is None:
            return None
        return OrganizationRecord(
            organization_id=organization.id,
            slug=organization.slug,
            name=organization.name,
            kind=organization.kind,
            created_at=organization.created_at,
            updated_at=organization.updated_at,
        )


def list_organizations(
    *, include_scenario_library: bool = False, include_archived: bool = True
) -> list[OrganizationRecord]:
    return sorted(
        (
            OrganizationRecord.model_validate(
                {
                    "organization_id": payload["id"],
                    "slug": payload["slug"],
                    "name": payload["name"],
                    "kind": payload.get("kind", "customer"),
                    "created_at": payload["created_at"],
                    "updated_at": payload["updated_at"],
                }
            )
            for payload in store.organizations.values()
            if (include_scenario_library or not payload.get("is_scenario_library"))
            and (include_archived or payload["status"] != "archived")
        ),
        key=lambda item: item.slug,
    )


def list_organizations_with_members() -> DevOrganizationListResponse:
    return DevOrganizationListResponse(
        items=[
            DevOrganizationSummary(
                organization=organization,
                members=list_team_members(organization.organization_id),
            )
            for organization in list_organizations()
        ]
    )


def _user_payload(*, user_id: str, email: str, display_name: str, is_active: bool = True) -> dict[str, object]:
    existing = store.users.get(user_id)
    created_at = existing["created_at"] if existing is not None else _now().isoformat()
    return {
        "id": user_id,
        "email": _normalize_email(email),
        "display_name": display_name,
        "is_active": is_active,
        "created_at": created_at,
        "updated_at": _now().isoformat(),
    }


def ensure_user(user_id: str, *, email: str, display_name: str | None = None, is_active: bool = True) -> dict[str, object]:
    payload = _user_payload(
        user_id=user_id,
        email=email,
        display_name=display_name or _display_name_from_email(email),
        is_active=is_active,
    )
    store.users[user_id] = payload
    return payload


def _memberships_for_org(organization_id: str) -> list[dict[str, object]]:
    return sorted(
        [payload for payload in store.memberships.values_where(organization_id=organization_id) if payload["organization_id"] == organization_id],
        key=lambda item: (item["created_at"], item["id"]),
    )


def _invite_payload(
    *,
    invite_id: str,
    organization_id: str,
    email: str,
    role: str,
    invited_by_user_id: str | None,
    invite_token_hash: str,
) -> dict[str, object]:
    existing = store.org_invites.get(invite_id)
    created_at = existing["created_at"] if existing is not None else _now().isoformat()
    return {
        "id": invite_id,
        "organization_id": organization_id,
        "email": _normalize_email(email),
        "role": role,
        "status": existing["status"] if existing is not None else "pending",
        "invite_token_hash": invite_token_hash,
        "invited_by_user_id": invited_by_user_id,
        "accepted_by_user_id": existing["accepted_by_user_id"] if existing is not None else None,
        "created_at": created_at,
        "updated_at": _now().isoformat(),
        "accepted_at": existing["accepted_at"] if existing is not None else None,
        "revoked_at": existing["revoked_at"] if existing is not None else None,
        "expires_at": (
            existing["expires_at"]
            if existing is not None
            else _expires_at().isoformat()
        ),
    }


def _team_member_from_membership(payload: dict[str, object], *, org_slug: str) -> TeamMember:
    user_payload = store.users.get(payload["user_id"])
    if user_payload is None:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Membership user missing")
    return TeamMember.model_validate(
        {
            "membership_id": payload["id"],
            "organization_id": payload["organization_id"],
            "org_slug": org_slug,
            "user_id": payload["user_id"],
            "email": user_payload["email"],
            "display_name": user_payload["display_name"],
            "role": payload["role"],
            "is_active": payload["is_active"],
            "created_at": payload["created_at"],
            "updated_at": payload["updated_at"],
        }
    )


def list_team_members(organization_id: str) -> list[TeamMember]:
    org = get_organization(organization_id)
    return [_team_member_from_membership(payload, org_slug=org.slug) for payload in _memberships_for_org(organization_id)]


def get_membership(organization_id: str, membership_id: str) -> dict[str, object]:
    payload = store.memberships.get(membership_id)
    if payload is None or payload["organization_id"] != organization_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")
    return payload


def get_active_membership(organization_id: str, user_id: str) -> dict[str, object] | None:
    for payload in _memberships_for_org(organization_id):
        if payload["user_id"] == user_id and payload["is_active"] is True:
            return payload
    return None


def ensure_membership(*, organization_id: str, user_id: str, role: str, is_active: bool = True) -> dict[str, object]:
    normalized_role = _require_staff_role(role)
    existing = get_active_membership(organization_id, user_id)
    membership_id = str(existing["id"]) if existing is not None else str(uuid4())
    current = store.memberships.get(membership_id)
    created_at = current["created_at"] if current is not None else _now().isoformat()
    payload = {
        "id": membership_id,
        "user_id": user_id,
        "organization_id": organization_id,
        "role": normalized_role,
        "is_active": is_active,
        "created_at": created_at,
        "updated_at": _now().isoformat(),
    }
    store.memberships[membership_id] = payload
    return payload


def build_current_user_session(
    *,
    user_id: str,
    organization_id: str,
    role: str,
    session_mode: str,
    db=None,
) -> CurrentUserSession:
    from app.core.portal_access import organization_config
    from app.schemas.org_portal import PORTAL_FEATURES

    with (SessionLocal() if db is None else nullcontext(db)) as db:
        user_payload = store.users.get_in_session(db, user_id)
        if user_payload is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        if user_payload["is_active"] is not True:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User is inactive")
        org = db.get(OrganizationModel, organization_id)
        if org is None:
            raise OrganizationMissingError(f"organization_missing:{organization_id}")
        features = organization_config(db, organization_id).portal_features
    permissions = ["dashboard:read", "team:read"] if role in {"org_admin", "org_staff"} else [f"{feature}:read" for feature in PORTAL_FEATURES if feature in features]
    if role == "org_admin":
        permissions.append("team:manage")
    return CurrentUserSession(
        portal_features=features, permissions=permissions,
        user_id=user_id,
        email=str(user_payload["email"]),
        display_name=str(user_payload["display_name"]),
        organization_id=organization_id,
        org_slug=org.slug,
        organization_name=org.name,
        role=role,
        session_mode=session_mode,
    )


def bootstrap_org(
    *,
    name: str,
    slug: str,
    admin_email: str,
    hiring_manager_email: str,
    hiring_specialist_email: str,
) -> DevBootstrapOrgResponse:
    resolved_slug = _slugify(slug)
    existing = get_organization_by_slug(resolved_slug)
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Organization slug already exists")

    organization_id = f"org_{resolved_slug}"
    organization = ensure_organization(organization_id, slug=resolved_slug, name=name)

    admin_user_id = f"{resolved_slug}_admin"
    hiring_manager_user_id = f"{resolved_slug}_hiring_manager"
    hiring_specialist_user_id = f"{resolved_slug}_hiring_specialist"
    ensure_user(admin_user_id, email=admin_email)
    ensure_user(hiring_manager_user_id, email=hiring_manager_email)
    ensure_user(hiring_specialist_user_id, email=hiring_specialist_email)
    ensure_membership(organization_id=organization.organization_id, user_id=admin_user_id, role="admin")
    ensure_membership(organization_id=organization.organization_id, user_id=hiring_manager_user_id, role="hiring_manager")
    ensure_membership(
        organization_id=organization.organization_id,
        user_id=hiring_specialist_user_id,
        role="hiring_specialist",
    )

    return DevBootstrapOrgResponse(organization=organization, members=list_team_members(organization.organization_id))


def issue_dev_login(*, org_slug: str, user_id: str) -> DevLoginAsResponse:
    organization = get_organization_by_slug(_slugify(org_slug))
    if organization is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    from app.core.security import issue_access_token
    from app.services.org_portal import require_active_organization, require_active_organization_id

    require_active_organization_id(organization.organization_id)
    membership = get_active_membership(organization.organization_id, user_id)
    if membership is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Active membership required")
    # login-as is unauthenticated, so bind the verified member's tenant before
    # the session reads its forced-RLS config.
    with (
        with_principal(
            PrincipalContext(
                tenant_id=organization.organization_id,
                user_id=user_id,
                actor_type="staff",
                roles=(str(membership["role"]),),
            )
        ),
        SessionLocal.begin() as db,
    ):
        org = db.scalar(
            select(OrganizationModel)
            .where(OrganizationModel.id == organization.organization_id)
            .with_for_update(read=True)
        )
        require_active_organization(org, 403)
        member = db.get(MembershipModel, membership["id"])
        if member is None or not member.is_active:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Active membership required")
        session = build_current_user_session(
            user_id=user_id,
            organization_id=organization.organization_id,
            role=member.role,
            session_mode="dev_impersonation",
            db=db,
        )
        issued = issue_access_token(
            role=member.role,
            user_id=user_id,
            organization_id=org.id,
            org_slug=org.slug,
            membership_id=member.id,
            auth_version=member.auth_version,
        )
        return DevLoginAsResponse(
            access_token=issued.access_token,
            token_type=issued.token_type,
            expires_at=issued.expires_at,
            kid=issued.kid,
            session=session,
        )


def _invite_from_payload(payload: dict[str, object], *, org_slug: str) -> PendingInvite:
    return PendingInvite.model_validate(
        {
            "invite_id": payload["id"],
            "organization_id": payload["organization_id"],
            "org_slug": org_slug,
            "email": payload["email"],
            "role": payload["role"],
            "status": payload["status"],
            "invited_by_user_id": payload["invited_by_user_id"],
            "accepted_by_user_id": payload["accepted_by_user_id"],
            "created_at": payload["created_at"],
            "updated_at": payload["updated_at"],
            "accepted_at": payload["accepted_at"],
            "revoked_at": payload["revoked_at"],
            "expires_at": payload["expires_at"],
        }
    )


def _created_invite_from_payload(
    payload: dict[str, object],
    *,
    org_slug: str,
    invite_token: str,
) -> TeamInviteCreateResponse:
    return TeamInviteCreateResponse(
        **_invite_from_payload(payload, org_slug=org_slug).model_dump(),
        invite_token=invite_token,
    )


def list_pending_invites(organization_id: str) -> list[PendingInvite]:
    org = get_organization(organization_id)
    rows = [
        _invite_from_payload(payload, org_slug=org.slug)
        for payload in store.org_invites.values_where(organization_id=organization_id, status="pending")
        if payload["organization_id"] == organization_id and payload["status"] == "pending"
    ]
    return sorted(rows, key=lambda item: item.created_at)


def create_invite(
    *,
    organization_id: str,
    email: str,
    role: str,
    invited_by_user_id: str,
) -> TeamInviteCreateResponse:
    org = get_organization(organization_id)
    normalized_email = _normalize_email(email)
    normalized_role = _require_staff_role(role)
    invite_token = uuid4().hex
    invite_token_hash = hash_org_invite_token(invite_token)
    now = _now()
    for payload in store.org_invites.values_where(organization_id=organization_id, status="pending"):
        if (
            payload["organization_id"] == organization_id
            and payload["email"] == normalized_email
            and payload["status"] == "pending"
        ):
            if _as_utc(payload["expires_at"]) > now:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=PENDING_INVITE_EXISTS_DETAIL,
                )
            payload = {
                **payload,
                "invite_token_hash": invite_token_hash,
                "expires_at": _expires_at(now).isoformat(),
                "updated_at": now.isoformat(),
            }
            store.org_invites[str(payload["id"])] = payload
            return _created_invite_from_payload(
                payload,
                org_slug=org.slug,
                invite_token=invite_token,
            )

    invite_id = str(uuid4())
    store.org_invites[invite_id] = _invite_payload(
        invite_id=invite_id,
        organization_id=organization_id,
        email=normalized_email,
        role=normalized_role,
        invited_by_user_id=invited_by_user_id,
        invite_token_hash=invite_token_hash,
    )
    return _created_invite_from_payload(
        store.org_invites[invite_id],
        org_slug=org.slug,
        invite_token=invite_token,
    )


def send_org_invite(
    *,
    invite_id: str,
    user: UserContext,
) -> EmailDelivery:
    from sqlalchemy import select

    from app.db.session import SessionLocal
    from app.models.identity import OrgInviteModel
    from app.services.email_deliveries import enqueue_email_delivery

    payload = store.org_invites.get(invite_id)
    if payload is None or payload["organization_id"] != user.tenant_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invite not found",
        )
    if payload["status"] != "pending" or payload.get("revoked_at") is not None:
        # COPY? Provisional organization-invite state error.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Invite is not pending",
        )

    delivery_config = InviteDeliveryConfig.from_settings()
    ensure_invite_delivery_routing_supported(
        user.tenant_id,
        delivery_config.provider,
    )
    delivery_id = uuid4()
    token = derive_org_invite_token(
        invite_id=UUID(invite_id),
        delivery_id=delivery_id,
    )
    token_hash = hash_org_invite_token(token)
    now = _now()
    expires_at = _expires_at(now)

    relative_accept_url = (
        f"/invites/accept?token={ORG_INVITE_TOKEN_PLACEHOLDER}"
    )
    message = build_org_invite_message(
        config=delivery_config,
        staff_label=_display_name_from_email(str(payload["email"])),
        recipient_email=str(payload["email"]),
        relative_accept_url=relative_accept_url,
        organization_name=get_organization(user.tenant_id).name,
        expires_at=expires_at,
    )

    with SessionLocal() as identity_db:
        invite = identity_db.scalar(
            select(OrgInviteModel)
            .where(OrgInviteModel.id == invite_id)
            .with_for_update()
        )
        if invite is None or invite.organization_id != user.tenant_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Invite not found",
            )
        if invite.status != "pending" or invite.revoked_at is not None:
            # COPY? Provisional organization-invite state error.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Invite is not pending",
            )
        invite.invite_token_hash = token_hash
        invite.expires_at = expires_at
        invite.updated_at = now
        identity_db.commit()

    try:
        return enqueue_email_delivery(
            user=user,
            kind="org_invite",
            org_invite_id=UUID(invite_id),
            recipient_email=message.recipient_email,
            subject=message.subject,
            html_body=message.html_body,
            text_body=message.text_body,
            reserved_token_hash=token_hash,
            reserved_token_expires_at=expires_at,
            delivery_id=delivery_id,
        )
    except ValueError:
        raise
    except Exception as exc:
        from app.repositories.audit import audit

        try:
            audit(
                user,
                "send_invite_failed",
                "org_invite",
                invite_id,
                {
                    "provider": delivery_config.provider,
                    "error_class": "enqueue_failed",
                },
            )
        except Exception as audit_exc:
            logger.exception(
                "org_invite_enqueue_failure_audit_failed: %s",
                job_error_detail(audit_exc),
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "The invite link was regenerated and the previously "
                "distributed link was invalidated, but email queueing "
                "failed. Retry the send."
            ),
        ) from exc


def accept_team_invite(
    *,
    invite_token: str,
    display_name: str,
) -> TeamInviteAcceptResponse:
    normalized_display_name = display_name.strip()
    invite_token_hash = hash_org_invite_token(invite_token)
    now = _now()
    with SessionLocal() as db:
        invite = db.scalar(
            select(OrgInviteModel)
            .where(OrgInviteModel.invite_token_hash == invite_token_hash)
            .with_for_update()
        )
        # The indexed hash-equality lookup is the comparison; this is the digest of a 256-bit token, so lookup timing is not exploitable.
        if invite is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=(
                    "Invitation token is invalid. Use the link from your "
                    "invitation email."
                ),
            )
        if invite.status == "accepted":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "This invitation has already been accepted. Sign in to "
                    "continue."
                ),
            )
        if invite.status == "revoked" or invite.revoked_at is not None:
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail=(
                    "This invitation was revoked. Ask an organization "
                    "administrator for a new invitation."
                ),
            )
        if _as_utc(invite.expires_at) <= now:
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail=(
                    "This invitation has expired. Ask an organization "
                    "administrator to send a new invitation."
                ),
            )
        if invite.status != "pending":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "This invitation cannot be accepted in its current state. "
                    "Ask an organization administrator for a new invitation."
                ),
            )

        organization = db.get(OrganizationModel, invite.organization_id)
        if organization is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "The organization for this invitation is unavailable. "
                    "Contact support before retrying."
                ),
            )
        if re.fullmatch(
            r"[a-z0-9]+(?:-[a-z0-9]+)*",
            organization.slug,
        ) is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "The organization for this invitation has an invalid "
                    "workspace address. Contact support before retrying."
                ),
            )

        normalized_email = _normalize_email(invite.email)
        user = db.scalar(
            select(UserModel)
            .where(UserModel.email == normalized_email)
            .with_for_update()
        )
        if user is None:
            user = UserModel(
                id=f"invite:{uuid4()}",
                email=normalized_email,
                display_name=normalized_display_name,
                is_active=True,
                created_at=now,
                updated_at=now,
            )
            db.add(user)
            db.flush()

        membership = db.scalar(
            select(MembershipModel)
            .where(
                MembershipModel.organization_id == invite.organization_id,
                MembershipModel.user_id == user.id,
                MembershipModel.is_active.is_(True),
            )
            .order_by(MembershipModel.created_at)
            .with_for_update()
        )
        if membership is None:
            membership = MembershipModel(
                id=str(uuid4()),
                user_id=user.id,
                organization_id=invite.organization_id,
                role=_require_staff_role(invite.role),
                is_active=True,
                created_at=now,
                updated_at=now,
            )
            db.add(membership)
        else:
            membership.role = _require_staff_role(invite.role)
            membership.is_active = True
            membership.updated_at = now

        invite.status = "accepted"
        invite.accepted_by_user_id = user.id
        invite.accepted_at = now
        invite.updated_at = now
        db.commit()

        return TeamInviteAcceptResponse(
            org_slug=organization.slug,
            organization_name=organization.name,
            display_name=user.display_name,
        )


def session_from_user_context(user: UserContext) -> CurrentUserSession:
    return build_current_user_session(
        user_id=user.user_id,
        organization_id=user.organization_id,
        role=user.role,
        session_mode="bearer",
    )
