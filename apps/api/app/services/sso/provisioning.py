"""SSO just-in-time provisioning: one membership per user and tenant, never for a disabled member or user."""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import select

from app.core.security import UserContext
from app.db.session import SessionLocal
from app.models.identity import MembershipModel, UserModel
from app.models.organizations import OrganizationModel
from app.repositories.audit import audit
from app.repositories.organization_lookup import slug_for_organization_id
from app.services.sso.errors import INACTIVE_MEMBER_ERROR, SSOError
from app.services.org_directory import _normalize_email, _now, _require_staff_role


def require_active_user(user_id: str) -> None:
    """Refuse an existing user who is disabled globally; a user without a row is new."""
    with SessionLocal() as db:
        user = db.get(UserModel, user_id)
    if user is not None and user.is_active is not True:
        raise SSOError(INACTIVE_MEMBER_ERROR)


def provision_membership(
    *, organization_id: str, user_id: str, email: str, display_name: str, role: str, issuer: str
) -> dict[str, object] | None:
    """Return the user's active membership, created if the user has none; None if all are disabled or the user is."""
    normalized_role = _require_staff_role(role)
    with SessionLocal.begin() as db:
        # memberships has no unique (tenant, user) key for legacy roles; the
        # organization row lock serializes this lookup and insert per tenant.
        db.scalar(
            select(OrganizationModel.id)
            .where(OrganizationModel.id == organization_id)
            .with_for_update(key_share=True)
        )
        members = db.scalars(
            select(MembershipModel)
            .where(MembershipModel.organization_id == organization_id, MembershipModel.user_id == user_id)
            .order_by(MembershipModel.created_at, MembershipModel.id)
        ).all()
        if members:
            active = next((member for member in members if member.is_active), None)
            return None if active is None else {"id": active.id, "role": active.role}
        # The ensure_user write, on this connection: a second checkout under the lock can drain the pool.
        now = _now()
        # Held to this commit: a global disable waits, so it cannot land between this check and the user and
        # membership writes. audit() below commits after, so its row can name a user disabled a moment later.
        user = db.get(UserModel, user_id, with_for_update=True)
        if user is None:
            user = UserModel(id=user_id, created_at=now)
            db.add(user)
        elif user.is_active is not True:
            return None  # SSO never sets a globally disabled user active.
        user.email, user.display_name, user.is_active, user.updated_at = _normalize_email(email), display_name, True, now
        membership_id = str(uuid4())
        db.add(MembershipModel(
            id=membership_id, user_id=user_id, organization_id=organization_id, role=normalized_role,
            is_active=True, created_at=now, updated_at=now,
        ))
    # Audit the auto-provision event so we can review onboarding spikes.
    audit(
        UserContext(
            role="admin",  # provisioning is a tenant-admin-equivalent action
            user_id="sso-provisioner",
            organization_id=organization_id,
            org_slug=slug_for_organization_id(organization_id),
        ),
        action="sso_auto_provision",
        resource_type="membership",
        resource_id=membership_id,
        metadata={"user_id": user_id, "default_role": role, "issuer": issuer},
    )
    return {"id": membership_id, "role": normalized_role}
