import os
import sys
import types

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
        "AIW_DATABASE_URL=postgresql+psycopg://runtime-db\n"
        "AIW_DATABASE_OWNER_URL=postgresql+psycopg://owner-db\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(module, "API_DIR", api_dir)
    monkeypatch.setenv("AIW_DATABASE_URL", "postgresql+psycopg://runtime-db")
    monkeypatch.setenv("AIW_DATABASE_OWNER_URL", "postgresql+psycopg://owner-db")
    monkeypatch.setattr(sys, "argv", ["cleanup_dev_organizations.py", "--apply"])

    observed_urls: list[str] = []
    service_module = types.ModuleType("app.services.dev_org_cleanup")

    def _cleanup_dev_organizations(*, dry_run: bool, keep_scenario_library: bool):
        assert keep_scenario_library is True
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

    service_module.cleanup_dev_organizations = _cleanup_dev_organizations
    monkeypatch.setitem(sys.modules, "app.services.dev_org_cleanup", service_module)

    assert module.main() == 0
    assert observed_urls == ["postgresql+psycopg://owner-db"]
