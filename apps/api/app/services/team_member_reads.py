"""Load team directories without a user lookup for every membership."""
from fastapi import HTTPException

from app.models.identity import MembershipModel
from app.repositories.store import store
from app.schemas.identity import OrganizationRecord, TeamMember


def team_member(membership: dict, user: dict | None, slug: str) -> TeamMember:
    if user is None:
        raise HTTPException(500, "Membership user missing")
    return TeamMember(
        membership_id=membership["id"], organization_id=membership["organization_id"],
        org_slug=slug, user_id=membership["user_id"], email=user["email"],
        display_name=user["display_name"], role=membership["role"], is_active=membership["is_active"],
        created_at=membership["created_at"], updated_at=membership["updated_at"],
    )


def members_by_organization(organizations: list[OrganizationRecord]) -> dict[str, list[TeamMember]]:
    slugs = {org.organization_id: org.slug for org in organizations}
    members = {key: [] for key in slugs}
    if not slugs:
        return members
    rows = store.memberships.values_where(MembershipModel.organization_id.in_(slugs))
    users = {user["id"]: user for user in store.users.get_many(row["user_id"] for row in rows)}
    for row in sorted(rows, key=lambda row: (row["created_at"], row["id"])):
        org = row["organization_id"]
        members[org].append(team_member(row, users.get(row["user_id"]), slugs[org]))
    return members
