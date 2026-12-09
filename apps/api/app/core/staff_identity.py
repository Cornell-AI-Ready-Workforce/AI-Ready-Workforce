from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.core.runtime_mode import is_production
from app.core.security import AuthenticationUnavailable, UserContext
from app.db.session import SessionLocal
from app.models.identity import (
    MembershipModel,
    SyntheticStaffAccessModel,
    UserModel,
)
from app.models.organizations import (
    OrganizationModel,
)


SYNTHETIC_STAFF_TOKEN_PREFIX = "aiw_stg_staff_"


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def resolve_synthetic_staff_token(raw_token: str) -> UserContext | None:
    settings = get_settings()
    if (
        not is_production(settings.runtime_env)
        or settings.deploy_tier != "dedicated"
        or settings.synthetic_staging is not True
        or settings.bootstrap_auth_enabled is not False
    ):
        return None

    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)
    try:
        with SessionLocal() as db:
            row = db.execute(
                select(
                    SyntheticStaffAccessModel,
                    UserModel,
                    MembershipModel,
                    OrganizationModel,
                )
                .join(
                    UserModel,
                    UserModel.id == SyntheticStaffAccessModel.user_id,
                )
                .join(
                    MembershipModel,
                    MembershipModel.id
                    == SyntheticStaffAccessModel.membership_id,
                )
                .join(
                    OrganizationModel,
                    OrganizationModel.id
                    == SyntheticStaffAccessModel.tenant_id,
                )
                .where(
                    SyntheticStaffAccessModel.token_hash == token_hash,
                )
            ).one_or_none()
    except SQLAlchemyError:
        raise AuthenticationUnavailable(
            "synthetic staff authentication unavailable"
        ) from None
    if row is None:
        return None

    access, user, membership, organization = row
    if access.revoked_at is not None or _as_utc(access.expires_at) <= now:
        return None
    if user.id != access.user_id or user.is_active is not True:
        return None
    if (
        membership.id != access.membership_id
        or membership.user_id != user.id
        or membership.organization_id != access.tenant_id
        or membership.role != "admin"
        or membership.is_active is not True
    ):
        return None
    if (
        organization.id != access.tenant_id
        or organization.slug != settings.dedicated_tenant_slug
        or organization.id != settings.dedicated_tenant_id
        or organization.status != "active"
    ):
        return None
    return UserContext(
        role="admin",
        user_id=user.id,
        organization_id=organization.id,
        org_slug=organization.slug,
    )


WS23_ROLES = ("org_admin", "org_staff")


def resolve_staff_claims(claims):
    """Read current identity state once per request, before installing scope."""
    try:
        with SessionLocal() as db:
            user = db.get(UserModel, claims["sub"])
            member = db.scalar(
                select(MembershipModel).where(
                    MembershipModel.id == claims.get("membership_id"),
                    MembershipModel.organization_id == (claims.get("organization_id") or claims.get("tenant_id")),
                    MembershipModel.user_id == claims["sub"],
                )
            )
            if (
                user is None
                or not user.is_active
                or member is None
                or not member.is_active
                or claims.get("auth_version") != member.auth_version
            ):
                return None
            from app.core.security import STAFF_ROLES

            if member.role not in (*STAFF_ROLES, *WS23_ROLES):
                return None
            org = db.get(OrganizationModel, member.organization_id)
            if org is None or org.status != "active" or claims.get("org_slug") != org.slug:
                return None
            if claims.get("auth_method") == "password" and (
                not member.password_hash or org.staff_auth_mode != "password"
            ):
                return None
            return UserContext(role=member.role, user_id=user.id, organization_id=org.id, org_slug=org.slug)
    except Exception as exc:
        raise AuthenticationUnavailable("Staff authentication store is unavailable") from exc
