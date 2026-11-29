from app.core.config import get_settings


def is_local_dedicated_tenant(organization_id: str, slug: str) -> bool:
    settings = get_settings()
    return (
        settings.deploy_tier == "dedicated"
        and organization_id == settings.dedicated_tenant_id
        and slug == settings.dedicated_tenant_slug
    )
