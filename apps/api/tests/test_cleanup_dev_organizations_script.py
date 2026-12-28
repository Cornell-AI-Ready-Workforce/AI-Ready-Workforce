import os
import sys
import types
from unittest.mock import MagicMock, Mock

import pytest

from scripts import cleanup_dev_organizations as module


def test_cleanup_dev_organizations_env_loader_preserves_caller_overrides(tmp_path, monkeypatch):
    api_dir = tmp_path / "apps" / "api"
    api_dir.mkdir(parents=True)
    (api_dir / ".env.local").write_text(
        "\n".join(
            [
                "AIW_DATABASE_URL=postgresql+psycopg://file-db",
                "AIW_MODEL_PROVIDER=smoke",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(module, "API_DIR", api_dir)
    monkeypatch.setenv("AIW_DATABASE_URL", "postgresql+psycopg://caller-db")
    monkeypatch.delenv("AIW_MODEL_PROVIDER", raising=False)

    assert module.load_local_runtime_env() == api_dir / ".env.local"
    assert os.environ["AIW_DATABASE_URL"] == "postgresql+psycopg://caller-db"
    assert os.environ["AIW_MODEL_PROVIDER"] == "smoke"


def test_cleanup_dev_organizations_apply_uses_owner_database_url(
    tmp_path,
    monkeypatch,
):
    api_dir = tmp_path / "apps" / "api"
    api_dir.mkdir(parents=True)
    (api_dir / ".env.local").write_text(
        "AIW_DATABASE_URL=postgresql+psycopg://runtime@localhost:5433/aiw_demo\n"
        "AIW_DATABASE_OWNER_URL=postgresql+psycopg://owner@localhost:5433/aiw_demo\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(module, "API_DIR", api_dir)
    monkeypatch.setenv("AIW_DATABASE_URL", "postgresql+psycopg://runtime@localhost:5433/aiw_demo")
    monkeypatch.setenv("AIW_DATABASE_OWNER_URL", "postgresql+psycopg://owner@localhost:5433/aiw_demo")
    monkeypatch.setattr(sys, "argv", ["cleanup_dev_organizations.py", "--apply"])

    observed_urls: list[str] = []
    service_module = types.ModuleType("app.services.dev_org_cleanup")

    def _cleanup_dev_organizations(*, dry_run: bool):
        assert dry_run is False
        observed_urls.append(os.environ["AIW_DATABASE_URL"])
        return types.SimpleNamespace(
            dry_run=False,
            seeded_demo_org=False,
            removed_slugs=[],
            removed_tenant_ids=[],
            kept_slugs=["aiw-demo"],
            removed_user_ids=[],
        )

    service_module.DevOrgCleanupError = RuntimeError
    service_module.cleanup_dev_organizations = _cleanup_dev_organizations
    monkeypatch.setitem(sys.modules, "app.services.dev_org_cleanup", service_module)

    assert module.main() == 0
    assert observed_urls == ["postgresql+psycopg://owner@localhost:5433/aiw_demo"]


@pytest.mark.parametrize("target", [
    "remote.test:5433/aiw_demo", "localhost:5433/production", "localhost:55433/aiw",
    "localhost:5433/aiw_demo?host=remote.test", "localhost:6543/aiw_demo",
])
def test_cleanup_refuses_untrusted_or_mismatched_owner(monkeypatch, tmp_path, target):
    monkeypatch.setattr(module, "API_DIR", tmp_path)
    monkeypatch.setattr(sys, "argv", ["cleanup", "--apply"])
    monkeypatch.setenv("AIW_DATABASE_URL", "postgresql+psycopg://localhost:5433/aiw_demo")
    monkeypatch.setenv("AIW_DATABASE_OWNER_URL", f"postgresql+psycopg://owner@{target}")
    service = Mock()
    monkeypatch.setitem(sys.modules, "app.services.dev_org_cleanup", service)
    with pytest.raises(SystemExit) as error:
        module.main()
    assert error.value.code == 2
    service.cleanup_dev_organizations.assert_not_called()


def test_cleanup_checks_the_bound_engine_before_discovery(monkeypatch):
    from app.services import dev_org_cleanup as cleanup

    monkeypatch.setattr(cleanup, "engine", Mock(url="postgresql+psycopg://remote.test:5433/aiw_demo"))
    lookup = Mock(side_effect=AssertionError("unexpected database read"))
    monkeypatch.setattr(cleanup, "list_organizations", lookup)
    with pytest.raises(cleanup.DevOrgCleanupError, match="local"):
        cleanup.cleanup_dev_organizations(dry_run=False)
    lookup.assert_not_called()


@pytest.mark.parametrize("restricted", [False, True])
def test_cleanup_protects_library_before_removing_tenants(monkeypatch, restricted):
    from app.services import dev_org_cleanup as cleanup

    db = MagicMock()
    db.scalars.return_value = ["library"]
    db.scalar.return_value = "scenario" if restricted else None
    monkeypatch.setattr(cleanup, "SessionLocal", MagicMock(return_value=MagicMock(__enter__=lambda self: db)))
    orgs = [types.SimpleNamespace(organization_id=key, slug=key) for key in ("library", "other")]
    monkeypatch.setattr(cleanup, "list_organizations", lambda **kwargs: orgs)
    monkeypatch.setattr(cleanup, "_tenant_ids_targeted_for_cleanup", lambda **kwargs: ["library", "other"])
    monkeypatch.setattr(cleanup, "_user_ids_targeted_for_cleanup", lambda **kwargs: [])
    remove = Mock(return_value=[])
    monkeypatch.setattr(cleanup, "_remove_tenants", remove)
    monkeypatch.setattr(cleanup, "_seed_demo_org", Mock())
    monkeypatch.setattr(cleanup, "_prune_demo_members_to_seeded_staff", lambda: [])
    if restricted:
        with pytest.raises(cleanup.DevOrgCleanupError, match="restricted scenario"):
            cleanup.cleanup_dev_organizations(dry_run=False)
        remove.assert_not_called()
    else:
        cleanup.cleanup_dev_organizations(dry_run=False)
        remove.assert_called_once_with(tenant_ids=["other"], removed_org_ids=["other"])


def test_private_pytest_server_accepts_a_random_loopback_port():
    from app.core.dev_cleanup_target import require_local_cleanup_target

    target = "localhost:6543/aiw_test_main_123_deadbeef"
    require_local_cleanup_target(f"postgresql+psycopg://runtime@{target}", f"postgresql+psycopg://owner@{target}")
