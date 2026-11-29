from __future__ import annotations

from app.schemas.tenancy import TenantConfig

from app.repositories.store import store

from app.db.tenant_config import TenantConfigMissingError


def get_tenant_config(tenant_id: str) -> TenantConfig:
    payload = store.tenant_configs.get(tenant_id)
    if payload is None:
        raise TenantConfigMissingError(f"tenant_config_missing:{tenant_id}")
    return TenantConfig.model_validate(payload)
