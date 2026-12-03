from fastapi import HTTPException, status

from app.repositories.organization_lookup import _slugify
from app.schemas.identity import DevBootstrapOrgResponse, DevOrganizationListResponse, DevOrganizationSummary
from app.services.team_member_reads import members_by_organization
from app.services.org_directory import (
    ensure_membership,
    ensure_organization,
    ensure_user,
    get_organization_by_slug,
    list_organizations,
    list_team_members,
)


def list_organizations_with_members() -> DevOrganizationListResponse:
    organizations = list_organizations()
    members = members_by_organization(organizations)
    return DevOrganizationListResponse(items=[
        DevOrganizationSummary(organization=org, members=members[org.organization_id]) for org in organizations
    ])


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
