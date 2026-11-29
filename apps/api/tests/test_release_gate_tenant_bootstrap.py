from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app.services.org_directory import get_organization
from app.db.tenant_config import TenantConfigMissingError
from app.repositories.tenant_config import get_tenant_config


ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = ROOT / "apps" / "api" / "scripts" / "bootstrap_release_gate_tenants.py"


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "bootstrap_release_gate_tenants",
        SCRIPT_PATH,
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_release_gate_bootstrap_provisions_both_router_configs(client) -> None:
    module = _load_module()

    assert module.main(environ={"GITHUB_ACTIONS": "true"}) == 0
    assert module.main(environ={"GITHUB_ACTIONS": "true"}) == 0

    expected = {
        "tenant_ci": ("tenant-ci", "Tenant CI"),
        "tenant_ci_load": ("tenant-ci-load", "Tenant CI Load"),
    }
    for tenant_id, (slug, name) in expected.items():
        organization = get_organization(tenant_id)
        config = get_tenant_config(tenant_id)

        assert organization.slug == slug
        assert organization.name == name
        assert config.tenant_id == tenant_id
        assert config.status == "active"
        assert config.isolation_tier == "shared"


def test_release_gate_bootstrap_refuses_non_github_actions_process(
    client,
    capsys,
) -> None:
    module = _load_module()

    assert module.main(environ={}) == 1

    assert "requires GITHUB_ACTIONS=true" in capsys.readouterr().err
    for tenant_id in ("tenant_ci", "tenant_ci_load"):
        with pytest.raises(TenantConfigMissingError):
            get_tenant_config(tenant_id)
