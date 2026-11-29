"""Real identity fixtures for HTTP isolation tests under the runtime DB role."""

from app.core.security import issue_access_token
from app.services.org_directory import ensure_membership, ensure_organization, ensure_user
from app.repositories.store import store


def provisioned_access_token(**kwargs):
    if kwargs["role"] != "candidate":
        tenant = kwargs.get("organization_id") or kwargs.get("tenant_id")
        if store.organizations.get(tenant) is None:
            ensure_organization(tenant, slug=kwargs.get("org_slug"))
        if store.users.get(kwargs["user_id"]) is None:
            ensure_user(kwargs["user_id"], email=f"{kwargs['user_id']}@fixtures.test")
        ensure_membership(organization_id=tenant, user_id=kwargs["user_id"], role=kwargs["role"])
    return issue_access_token(**kwargs)
