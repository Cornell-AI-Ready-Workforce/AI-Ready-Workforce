from __future__ import annotations

from pathlib import Path

from app.core.security import UserContext
from app.schemas.tenancy import TenantConfigUpdateRequest
from app.services.org_directory import ensure_organization
from app.repositories.store import store
from app.services.tenant_config import update_tenant_config


def _admin(tenant_id: str) -> UserContext:
    return UserContext(
        user_id=f"admin_{tenant_id}",
        organization_id=tenant_id,
        role="admin",
        org_slug=tenant_id.replace("_", "-"),
    )


def _register_tenant(tenant_id: str, connection_url: str, *, isolated: bool = True) -> None:
    ensure_organization(tenant_id)
    if isolated:
        update_tenant_config(
            _admin(tenant_id),
            TenantConfigUpdateRequest(isolation_tier="isolated_data"),
            tier_change_allowed=True,
        )
    store.tenant_databases[tenant_id] = {
        "tenant_id": tenant_id,
        "connection_url": connection_url,
        "kms_key_id": None,
    }


def test_migrate_all_isolated_runs_registered_isolated_tenants(client, monkeypatch) -> None:
    from scripts import migrate_all_isolated

    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(migrate_all_isolated, "_upgrade_tenant_schema",
                        lambda url, *, tenant_id: calls.append((url, tenant_id)))

    _register_tenant("tenant_alpha", "postgresql+psycopg://owner:secret@db/alpha")
    _register_tenant("tenant_beta", "postgresql+psycopg://owner:secret@db/beta")
    _register_tenant("tenant_shared", "postgresql+psycopg://owner:secret@db/shared", isolated=False)

    report = migrate_all_isolated.migrate_all_isolated_tenants()

    assert report["ok"] is True
    assert calls == [
        ("postgresql+psycopg://owner:secret@db/alpha", "tenant_alpha"),
        ("postgresql+psycopg://owner:secret@db/beta", "tenant_beta"),
    ]
    assert [item["tenant_id"] for item in report["tenants"]] == ["tenant_alpha", "tenant_beta"]
    assert report["tenants"][0]["status"] == "migrated"
    assert report["tenants"][0]["connection_url_redacted"] == "postgresql+psycopg://owner:***@db/alpha"


def test_migrate_all_isolated_reports_failures_without_hiding_later_tenants(client, monkeypatch) -> None:
    from scripts import migrate_all_isolated

    calls: list[str] = []

    def fake_upgrade(url: str, *, tenant_id: str) -> None:
        calls.append(url)
        if url.endswith("/broken"):
            raise RuntimeError("database unavailable")

    monkeypatch.setattr(migrate_all_isolated, "_upgrade_tenant_schema", fake_upgrade)
    _register_tenant("tenant_ok", "postgresql+psycopg://owner:secret@db/ok")
    _register_tenant("tenant_broken", "postgresql+psycopg://owner:secret@db/broken")
    _register_tenant("tenant_later", "postgresql+psycopg://owner:secret@db/later")

    report = migrate_all_isolated.migrate_all_isolated_tenants()

    assert report["ok"] is False
    assert calls == [
        "postgresql+psycopg://owner:secret@db/broken",
        "postgresql+psycopg://owner:secret@db/later",
        "postgresql+psycopg://owner:secret@db/ok",
    ]
    by_tenant = {item["tenant_id"]: item for item in report["tenants"]}
    assert by_tenant["tenant_broken"]["status"] == "failed"
    assert by_tenant["tenant_broken"]["error"] == "RuntimeError: database unavailable"
    assert by_tenant["tenant_later"]["status"] == "migrated"
    assert by_tenant["tenant_ok"]["status"] == "migrated"


def test_migrate_all_isolated_rejects_empty_registered_connection_url(client) -> None:
    from scripts import migrate_all_isolated

    _register_tenant("tenant_empty", "")

    report = migrate_all_isolated.migrate_all_isolated_tenants()

    assert report["ok"] is False
    assert report["tenants"] == [
        {
            "tenant_id": "tenant_empty",
            "status": "failed",
            "error": "ValueError: tenant tenant_empty has an empty connection_url",
        }
    ]


def test_migrate_all_isolated_exits_nonzero_on_failure(client, monkeypatch, capsys) -> None:
    from scripts import migrate_all_isolated

    def fake_migrate(*, tenant_id: str | None = None) -> dict:
        assert tenant_id is None
        return {
            "ok": False,
            "tenant_count": 1,
            "tenants": [
                {
                    "tenant_id": "tenant_broken",
                    "status": "failed",
                    "error": "RuntimeError: database unavailable",
                }
            ],
        }

    monkeypatch.setattr(migrate_all_isolated, "migrate_all_isolated_tenants", fake_migrate)

    assert migrate_all_isolated.main([]) == 1
    payload = capsys.readouterr().out
    assert '"ok": false' in payload
    assert '"tenant_broken"' in payload


def test_makefile_exposes_migrate_all_target() -> None:
    repo_root = Path(__file__).resolve().parents[3]
    makefile = (repo_root / "Makefile").read_text()

    assert "migrate-all:" in makefile
    assert "apps/api/scripts/migrate_all_isolated.py" in makefile


def test_isolated_upgrade_forwards_the_registered_tenant(monkeypatch):
    from scripts import migrate_all_isolated

    calls = []
    monkeypatch.setattr(migrate_all_isolated, '_prepare_target_schema',
                        lambda url, *, tenant_id: calls.append((url, tenant_id)))
    migrate_all_isolated._upgrade_tenant_schema('postgresql+psycopg://db/isolated', tenant_id='tenant_a')
    assert calls == [('postgresql+psycopg://db/isolated', 'tenant_a')]


def test_isolated_alembic_configuration_binds_the_backfill_tenant(monkeypatch):
    from app.services import tenant_migration

    configs = []
    monkeypatch.setattr(tenant_migration.command, 'upgrade', lambda config, target: configs.append((config, target)))
    tenant_migration._prepare_target_schema('postgresql+psycopg://db/isolated', tenant_id='tenant_a')
    config, target = configs[0]
    assert target == 'head'
    assert config.attributes['migration_tenant_id'] == 'tenant_a'
    assert config.attributes['database_url_override'] == 'postgresql+psycopg://db/isolated'
