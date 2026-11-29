"""Phase 2B.5 — per-tenant database router.

Verifies that the router:
- Returns the shared engine for tenants on ``isolation_tier='shared'``.
- Returns a per-tenant engine for ``isolation_tier='isolated_data'``,
  pulled from ``tenant_databases.connection_url``.
- Caches engines per ``tenant_id`` so repeat lookups don't reconstruct.
- Raises a clean error when an isolated tenant has no connection
  registered.
- ``get_session_for_current_tenant()`` opens against the right engine.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import event, text

from app.core.security import UserContext
from app.core.principal_context import PrincipalContext, with_principal
from app.db.router import (
    TenantRoutingError,
    clear_engine_cache,
    get_engine_for_tenant,
    get_session_for_current_tenant,
    get_session_for_tenant,
)
from app.db.session import SessionLocal, engine as shared_engine
from app.models.jobs import JobRunModel
from app.services.job_dispatch import list_tenants_with_pending_jobs, worker_principal_for_tenant
from app.services.org_directory import ensure_organization
from app.repositories.store import store
from app.services.tenant_config import update_tenant_config
from app.schemas.tenancy import TenantConfigUpdateRequest


def _admin(tenant_id: str = "tenant_a") -> UserContext:
    return UserContext(
        user_id=f"admin_{tenant_id}",
        organization_id=tenant_id,
        role="admin",
        org_slug=tenant_id.replace("_", "-"),
    )


def test_shared_tier_returns_shared_engine(client) -> None:
    clear_engine_cache()
    engine = get_engine_for_tenant("tenant_a")
    assert engine is shared_engine


def test_routed_reads_cache_tier_until_ttl_then_refresh(client, monkeypatch):
    from app.db import tenant_config

    clear_engine_cache()
    clock = [100.0]
    monkeypatch.setattr(tenant_config, "monotonic", lambda: clock[0], raising=False)
    statements = []

    def count(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(shared_engine, "before_cursor_execute", count)
    try:
        for instant, expected_queries in ((100.0, 2), (129.9, 1), (130.0, 2)):
            clock[0] = instant
            statements.clear()
            with get_session_for_tenant("tenant_a") as db:
                assert db.scalar(text("SELECT 1")) == 1
            # No request principal here, so these are data queries only.
            assert len(statements) == expected_queries
        # Simulate another process updating the registry. Expiry must read the
        # new tier, not merely repeat a query while retaining the old route.
        with SessionLocal() as db:
            db.execute(text("UPDATE tenant_configs SET isolation_tier = 'isolated_data' WHERE tenant_id = 'tenant_a'"))
            db.commit()
        clock[0] = 159.9
        assert get_engine_for_tenant("tenant_a") is shared_engine
        clock[0] = 160.0
        with pytest.raises(TenantRoutingError):
            get_engine_for_tenant("tenant_a")
    finally:
        event.remove(shared_engine, "before_cursor_execute", count)
        clear_engine_cache()


def test_tier_write_invalidates_cached_route_and_keeps_tenants_separate(client):
    clear_engine_cache()
    ensure_organization("tenant_cache_other")
    assert get_engine_for_tenant("tenant_a") is shared_engine
    assert get_engine_for_tenant("tenant_cache_other") is shared_engine
    update_tenant_config(_admin(), TenantConfigUpdateRequest(isolation_tier="isolated_data"), tier_change_allowed=True)
    with pytest.raises(TenantRoutingError):
        get_engine_for_tenant("tenant_a")
    assert get_engine_for_tenant("tenant_cache_other") is shared_engine
    update_tenant_config(_admin(), TenantConfigUpdateRequest(isolation_tier="shared"), tier_change_allowed=True)
    assert get_engine_for_tenant("tenant_a") is shared_engine


def test_tier_lookup_does_not_block_other_tenants_or_cache_a_concurrent_old_read(client):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, get_ident
    from app.db.tenant_config import get_tenant_isolation_tier

    ensure_organization("tenant_cache_other")
    clear_engine_cache()
    assert get_tenant_isolation_tier("tenant_cache_other") == "shared"
    reading, release = Event(), Event()
    reader_thread = []

    def pause_read(conn, cursor, statement, parameters, context, executemany):
        if reader_thread == [get_ident()] and statement.startswith("SELECT tenant_configs.isolation_tier"):
            reading.set()
            assert release.wait(10), "test did not release the database read"

    def read():
        reader_thread.append(get_ident())
        return get_tenant_isolation_tier("tenant_a")

    event.listen(shared_engine, "after_cursor_execute", pause_read)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = pool.submit(read)
            try:
                assert reading.wait(5)
                assert pool.submit(get_tenant_isolation_tier, "tenant_cache_other").result(timeout=2) == "shared"
                pool.submit(update_tenant_config, _admin(), TenantConfigUpdateRequest(isolation_tier="dedicated"), tier_change_allowed=True).result(timeout=2)
            finally:
                release.set()
            assert pending.result(timeout=2) == "shared"
        assert get_tenant_isolation_tier("tenant_a") == "dedicated"
    finally:
        release.set()
        event.remove(shared_engine, "after_cursor_execute", pause_read)
        clear_engine_cache()


def test_session_family_read_supports_sqlite_isolated_plane(client, admin_headers, tmp_path):
    from app.services.tenant_migration import migrate_tenant_to_isolated
    migrate_tenant_to_isolated(_admin(), connection_url=f"sqlite+pysqlite:///{tmp_path / 'reader.db'}")
    response = client.post("/v1/sessions", headers=admin_headers,
        json={"task_family_id": str(uuid4()), "candidate_id": "sqlite_reader"})
    assert response.status_code == 404, response.text


def test_isolated_tier_uses_per_tenant_url(client, tmp_path) -> None:
    clear_engine_cache()
    isolated_db_path = tmp_path / "tenant_b_isolated.db"
    isolated_url = f"sqlite+pysqlite:///{isolated_db_path}"

    ensure_organization("tenant_b")
    update_tenant_config(
        _admin("tenant_b"),
        TenantConfigUpdateRequest(isolation_tier="isolated_data"),
        tier_change_allowed=True,
    )
    store.tenant_databases["tenant_b"] = {
        "tenant_id": "tenant_b",
        "connection_url": isolated_url,
        "kms_key_id": None,
        "provisioned_at": datetime.now(timezone.utc),
        "updated_at": datetime.now(timezone.utc),
    }

    engine = get_engine_for_tenant("tenant_b")
    assert engine is not shared_engine
    # The engine connects against the per-tenant URL.
    assert str(engine.url) == isolated_url


def test_isolated_engine_is_cached(client, tmp_path) -> None:
    clear_engine_cache()
    isolated_db_path = tmp_path / "tenant_c.db"
    isolated_url = f"sqlite+pysqlite:///{isolated_db_path}"

    ensure_organization("tenant_c")
    update_tenant_config(
        _admin("tenant_c"),
        TenantConfigUpdateRequest(isolation_tier="isolated_data"),
        tier_change_allowed=True,
    )
    store.tenant_databases["tenant_c"] = {
        "tenant_id": "tenant_c",
        "connection_url": isolated_url,
        "kms_key_id": None,
        "provisioned_at": datetime.now(timezone.utc),
        "updated_at": datetime.now(timezone.utc),
    }

    e1 = get_engine_for_tenant("tenant_c")
    e2 = get_engine_for_tenant("tenant_c")
    assert e1 is e2


def test_isolated_tier_without_registry_row_raises(client) -> None:
    clear_engine_cache()
    ensure_organization("tenant_orphan")
    update_tenant_config(
        _admin("tenant_orphan"),
        TenantConfigUpdateRequest(isolation_tier="isolated_data"),
        tier_change_allowed=True,
    )
    # No row in tenant_databases.
    with pytest.raises(TenantRoutingError):
        get_engine_for_tenant("tenant_orphan")


def test_get_session_for_tenant_uses_routed_engine(client, tmp_path) -> None:
    clear_engine_cache()
    isolated_db_path = tmp_path / "tenant_d.db"
    isolated_url = f"sqlite+pysqlite:///{isolated_db_path}"
    ensure_organization("tenant_d")
    update_tenant_config(
        _admin("tenant_d"),
        TenantConfigUpdateRequest(isolation_tier="isolated_data"),
        tier_change_allowed=True,
    )
    store.tenant_databases["tenant_d"] = {
        "tenant_id": "tenant_d",
        "connection_url": isolated_url,
        "kms_key_id": None,
        "provisioned_at": datetime.now(timezone.utc),
        "updated_at": datetime.now(timezone.utc),
    }

    # Empty isolated DB initially — bind shouldn't see shared-tenant rows.
    with get_session_for_tenant("tenant_d") as session:
        result = session.execute(text("SELECT 1")).scalar()
        assert result == 1

    # The shared engine is unaffected.
    with SessionLocal() as session:
        result = session.execute(text("SELECT 1")).scalar()
        assert result == 1


def test_get_session_for_current_tenant_uses_principal(client, tmp_path) -> None:
    clear_engine_cache()
    isolated_url = f"sqlite+pysqlite:///{tmp_path / 'principal_routed.db'}"
    ensure_organization("tenant_principal")
    update_tenant_config(
        _admin("tenant_principal"),
        TenantConfigUpdateRequest(isolation_tier="isolated_data"),
        tier_change_allowed=True,
    )
    store.tenant_databases["tenant_principal"] = {
        "tenant_id": "tenant_principal",
        "connection_url": isolated_url,
        "kms_key_id": None,
        "provisioned_at": datetime.now(timezone.utc),
        "updated_at": datetime.now(timezone.utc),
    }

    principal = PrincipalContext(
        tenant_id="tenant_principal",
        user_id="u",
        actor_type="staff",
        roles=("admin",),
    )
    with with_principal(principal):
        session = get_session_for_current_tenant()
    try:
        assert str(session.bind.url) == isolated_url
    finally:
        session.close()


def test_get_session_for_current_tenant_falls_back_when_no_principal(
    client,
) -> None:
    clear_engine_cache()
    session = get_session_for_current_tenant()
    try:
        assert session.bind is shared_engine
    finally:
        session.close()


def test_clear_engine_cache_drops_all(client, tmp_path) -> None:
    clear_engine_cache()
    isolated_url = f"sqlite+pysqlite:///{tmp_path / 'cleared.db'}"
    ensure_organization("tenant_e")
    update_tenant_config(
        _admin("tenant_e"),
        TenantConfigUpdateRequest(isolation_tier="isolated_data"),
        tier_change_allowed=True,
    )
    store.tenant_databases["tenant_e"] = {
        "tenant_id": "tenant_e",
        "connection_url": isolated_url,
        "kms_key_id": None,
        "provisioned_at": datetime.now(timezone.utc),
        "updated_at": datetime.now(timezone.utc),
    }

    e1 = get_engine_for_tenant("tenant_e")
    clear_engine_cache()
    e2 = get_engine_for_tenant("tenant_e")
    assert e1 is not e2


def test_isolated_engine_cache_evicts_least_recently_used(
    client, tmp_path, monkeypatch
) -> None:
    from app.core.config import get_settings

    clear_engine_cache()
    monkeypatch.setattr(get_settings(), "database_isolated_engine_cache_size", 1)
    for tenant_id in ("tenant_cache_a", "tenant_cache_b"):
        isolated_url = f"sqlite+pysqlite:///{tmp_path / f'{tenant_id}.db'}"
        ensure_organization(tenant_id)
        update_tenant_config(
            _admin(tenant_id),
            TenantConfigUpdateRequest(isolation_tier="isolated_data"),
            tier_change_allowed=True,
        )
        store.tenant_databases[tenant_id] = {
            "tenant_id": tenant_id,
            "connection_url": isolated_url,
            "kms_key_id": None,
            "provisioned_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        }

    first = get_engine_for_tenant("tenant_cache_a")
    get_engine_for_tenant("tenant_cache_b")
    rebuilt = get_engine_for_tenant("tenant_cache_a")

    assert rebuilt is not first


def test_dispatch_discovers_jobs_in_isolated_tenant_database(client, tmp_path) -> None:
    clear_engine_cache()
    isolated_url = f"sqlite+pysqlite:///{tmp_path / 'tenant_jobs.db'}"
    ensure_organization("tenant_jobs")
    update_tenant_config(
        _admin("tenant_jobs"),
        TenantConfigUpdateRequest(isolation_tier="isolated_data"),
        tier_change_allowed=True,
    )
    store.tenant_databases["tenant_jobs"] = {
        "tenant_id": "tenant_jobs",
        "connection_url": isolated_url,
        "kms_key_id": None,
        "provisioned_at": datetime.now(timezone.utc),
        "updated_at": datetime.now(timezone.utc),
    }

    principal = worker_principal_for_tenant("tenant_jobs")
    with with_principal(principal):
        with get_session_for_tenant("tenant_jobs") as db:
            db.add(
                JobRunModel(
                    id=str(uuid4()),
                    tenant_id="tenant_jobs",
                    created_by="worker-test",
                    job_type="generate",
                    target_type="case",
                    target_id="case_1",
                    status="pending",
                    request_payload={},
                    result_payload=None,
                    error_code=None,
                    error_detail=None,
                    attempt_count=0,
                    max_attempts=3,
                    created_at=datetime.now(timezone.utc),
                    updated_at=datetime.now(timezone.utc),
                    next_attempt_at=None,
                )
            )
            db.commit()

    assert "tenant_jobs" in list_tenants_with_pending_jobs()
