"""Legacy PATCH /v1/team/members: role and active-state changes under the staff-portal guards."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.identity import MembershipModel
from app.services.team_member_reads import team_member
from app.repositories.store import store
from app.schemas.identity import TeamMember
from app.services.org_directory import (
    _require_staff_role,
    get_membership,
    get_organization,
)
from app.services.org_portal import end_member_access, lock_admins_then_member, refuse_last_admin_removal

LEGACY_ADMIN = "admin"


def update_team_member(
    *,
    organization_id: str,
    membership_id: str,
    actor_user_id: str,
    role: str | None = None,
    is_active: bool | None = None,
) -> TeamMember:
    # The disable lock order; the update writes only role, is_active, updated_at
    # and, on disable, auth_version and the member's open setup links.
    with SessionLocal.begin() as db:
        legacy_admins: list[str] = []

        def lock_target() -> MembershipModel | None:
            # Active legacy admins next, in ID order, so concurrent disables see one count.
            legacy_admins.extend(db.scalars(
                select(MembershipModel.id)
                .where(MembershipModel.organization_id == organization_id, MembershipModel.role == LEGACY_ADMIN,
                       MembershipModel.is_active.is_(True))
                .order_by(MembershipModel.id)
                .with_for_update()
            ).all())
            return db.scalar(
                select(MembershipModel)
                .where(MembershipModel.organization_id == organization_id, MembershipModel.id == membership_id)
                .with_for_update()
            )

        member, active_admins = lock_admins_then_member(db, organization_id, lock_target)
        if member is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")
        new_role = _require_staff_role(role) if role is not None else member.role
        if is_active is False and member.user_id == actor_user_id:
            # The staff-portal disable refusal, verbatim.
            raise HTTPException(409, {
                "error_code": "cannot_disable_self", "detail": "Cannot disable your own membership",
            })
        if is_active is False or new_role != member.role:
            refuse_last_admin_removal(member, active_admins)
        if is_active is False and member.is_active and member.role == LEGACY_ADMIN and len(legacy_admins) <= 1:
            # The portal has no legacy-admin refusal; this reuses the last_org_admin one.
            raise HTTPException(409, {
                "error_code": "last_org_admin", "detail": "Cannot disable the last active org admin",
            })
        if is_active is False and member.is_active:
            end_member_access(db, member)
        elif is_active is not None:
            # Re-enable restores access only: the disable already bumped auth_version and revoked setup links.
            member.is_active = is_active
        member.role = new_role
        member.updated_at = datetime.now(timezone.utc)
    membership = get_membership(organization_id, membership_id)
    return team_member(membership, store.users.get(membership["user_id"]), get_organization(organization_id).slug)
