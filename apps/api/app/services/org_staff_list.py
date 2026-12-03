from datetime import datetime, timezone

from sqlalchemy import select

from app.core.staff_identity import WS23_ROLES
from app.db.session import SessionLocal
from app.models.identity import MembershipModel, StaffSetupTokenModel, UserModel
from app.schemas.org_portal import OrgStaffListResponse, OrgStaffMember


def linked_members(db, organization_id, members, now):
    # Only an active member without a password is pending or expired, so only those need a link.
    ids = [member.id for member in members if member.is_active and not member.password_hash]
    if not ids:
        return set()
    return set(db.scalars(
        select(StaffSetupTokenModel.membership_id).where(
            StaffSetupTokenModel.tenant_id == organization_id,
            StaffSetupTokenModel.membership_id.in_(ids),
            StaffSetupTokenModel.consumed_at.is_(None),
            StaffSetupTokenModel.revoked_at.is_(None),
            StaffSetupTokenModel.expires_at > now,
        )
    ))


def member_dto(member, email, linked):
    state = (
        "disabled" if not member.is_active else "active" if member.password_hash else "pending" if linked else "expired"
    )
    return OrgStaffMember(
        membership_id=member.id, email=email, role=member.role, status=state, last_signed_in_at=member.last_signed_in_at
    )


def staff_identities(organization_id):
    # Identities remain authoritative in the shared plane after tenant migration.
    with SessionLocal() as identity_db:
        return identity_db.execute(
            select(MembershipModel, UserModel.email)
            .join(UserModel, UserModel.id == MembershipModel.user_id)
            .where(MembershipModel.organization_id == organization_id, MembershipModel.role.in_(WS23_ROLES))
            .order_by(MembershipModel.created_at, MembershipModel.id)
        ).all()


def list_staff(db, organization_id, *, identities):
    linked = linked_members(db, organization_id, [member for member, _ in identities], datetime.now(timezone.utc))
    return OrgStaffListResponse(items=[member_dto(member, email, member.id in linked) for member, email in identities])
