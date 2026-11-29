"""Phase 2B.5 follow-on — migrate a tenant from shared → isolated_data.

The migration service:

* Validates the tenant exists and isn't already on isolated_data.
* Creates schema in the destination DB (Base.metadata.create_all).
* Copies every TENANT_OWNED row keyed on ``tenant_id == <tenant>`` from
  the shared engine into the destination.
* Registers the destination URL in ``tenant_databases``.
* Flips ``tenant_config.isolation_tier`` to ``isolated_data``.
* Audits the migration on the tenant chain.
* Idempotent on re-run (rows already present don't double-insert).

A ``--dry-run`` flag returns the row counts that *would* be copied
without mutating anything.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from helpers import ensure_task_family
from app.core.security import UserContext
from app.db.session import SessionLocal
from app.models.sessions import (
    SessionModel,
)
from app.models.events import (
    EventLogModel,
)
from app.models.organizations import (
    TenantConfigModel,
    TenantDatabaseRegistryModel,
)
from app.repositories.audit import audit  # noqa: F401  (ensures import is reachable)
from app.services.tenant_migration import (
    TenantMigrationError,
    migrate_tenant_to_isolated,
)
from app.repositories.store import store
from app.services import tenant_migration
from test_sync_family_script import authored_activation as authored_activation


@pytest.fixture(autouse=True)
def drain_waits(migration_sleep):
    waits = []

    def wait(seconds):
        # The routing change must be committed before the drain starts.
        with SessionLocal() as db:
            assert db.get(TenantConfigModel, "tenant_a").isolation_tier == "isolated_data"
        waits.append(seconds)

    migration_sleep.side_effect = wait
    return waits


def _admin(tenant_id: str = "tenant_a") -> UserContext:
    return UserContext(
        user_id=f"admin_{tenant_id}",
        organization_id=tenant_id,
        role="admin",
        org_slug=tenant_id.replace("_", "-"),
    )


@pytest.fixture(params=["postgresql", "sqlite"])
def family_migration_target(request, tmp_path):
    from app.db.router import clear_engine_cache
    if request.param == "sqlite":
        yield f"sqlite+pysqlite:///{tmp_path / 'family.db'}"
        clear_engine_cache()
        return
    from sqlalchemy import text
    from conftest import _replace_database, _ADMIN_URL
    from database_bootstrap import admin_engine
    database = f"aiw_family_migration_{uuid4().hex}"
    engine = admin_engine(_ADMIN_URL)
    try:
        with engine.connect() as db:
            db.execute(text(f'CREATE DATABASE "{database}"'))
        yield _replace_database(_ADMIN_URL, database)
    finally:
        clear_engine_cache()
        with engine.connect() as db:
            db.execute(text(f'DROP DATABASE IF EXISTS "{database}"'))
        engine.dispose()


@pytest.mark.parametrize("legacy_owner", [False, True])
def test_migrated_authored_family_launches_and_activates(
    client, admin_headers, authored_activation, family_migration_target, legacy_owner,
):
    from app.core.principal_context import PrincipalContext, with_principal
    from app.models.instruments import RubricModel
    from app.services.tenant_export import export_tenant
    from app.services.audit_integrity import verify_audit_chain
    from app.repositories.runtime import case_repository

    family, payload, _ = authored_activation
    shared_rubric = store.rubrics[family.rubric_id]
    if legacy_owner:
        shared_rubric["owner_tenant_id"] = None
        store.rubrics[family.rubric_id] = shared_rubric
    # Unreferenced historical global rubrics do not belong in this tenant's copy.
    unreferenced_id = uuid4()
    store.rubrics[unreferenced_id] = {
        **shared_rubric, "id": str(unreferenced_id), "owner_tenant_id": None,
    }
    foreign_rubric_id = uuid4()
    store.rubrics[foreign_rubric_id] = {
        **shared_rubric, "id": str(foreign_rubric_id), "owner_tenant_id": "tenant_b",
    }
    principal = PrincipalContext(tenant_id="tenant_a", user_id="admin_1", actor_type="staff", roles=("admin",))
    with with_principal(principal):
        exported = export_tenant("tenant_a")
        assert exported["tables"]["rubrics"]["sample_ids"] == [str(family.rubric_id)]
        migrated = migrate_tenant_to_isolated(_admin(), connection_url=family_migration_target)
        assert migrated["tables"]["rubrics"]["inserted"] == 1
        assert store.rubrics[family.rubric_id]["owner_tenant_id"] == "tenant_a"
        session = client.post("/v1/sessions", headers=admin_headers,
            json={"task_family_id": str(family.id), "candidate_id": "after_migration"})
        assert session.status_code == 201, session.text
        payload["authored_content"]["rubric"]["dimensions"][0]["anchor"] = "Isolated activation anchor."
        activated = client.post(f"/v1/task-families/{family.id}/activate", headers=admin_headers, json=payload)
        assert activated.status_code == 200, activated.text
        content = case_repository.get_family_content(family.id, tenant_id="tenant_a")
        assert content.rubrics[family.rubric_id]["dimensions"][0]["anchor"] == "Isolated activation anchor."
        assert store.rubrics.get(foreign_rubric_id) is None
        assert export_tenant("tenant_a")["tables"]["rubrics"]["sample_ids"] == [str(family.rubric_id)]
        store.audit_logs.append({
            "tenant_id": "tenant_a", "actor_role": "admin", "action": "offset_timestamp",
            "resource_type": "task_family", "resource_id": str(family.id),
            "created_at": "2099-06-20T15:00:00+02:00",
        })
        # Exercise tail clamping after the offset-aware entry as well.
        store.audit_logs.append({
            "tenant_id": "tenant_a", "actor_role": "admin", "action": "after_offset",
            "resource_type": "task_family", "resource_id": str(family.id),
            "created_at": "2099-06-20T14:00:00+02:00",
        })
        assert verify_audit_chain(list(store.audit_logs)).valid
    with SessionLocal() as db:
        assert db.get(RubricModel, str(family.rubric_id)).dimensions == shared_rubric["dimensions"]


def _seed_tenant_rows(tenant_id: str, *, count: int = 3) -> list[str]:
    """Insert ``count`` SessionModel rows for the tenant; return the IDs."""
    from session_instrument_fixtures import session_instrument_columns
    ids: list[str] = []
    now = datetime.now(timezone.utc)
    # SQLite now enforces the sessions -> task_families composite FK; seed each
    # referenced task family (+ its case_spec parent) first.
    for i in range(count):
        ensure_task_family(f"tf_{i}", tenant_id=tenant_id)
    with SessionLocal() as db:
        for i in range(count):
            sid = str(uuid4())
            ids.append(sid)
            db.add(
                SessionModel(
                    id=sid,
                    tenant_id=tenant_id,
                    **session_instrument_columns(tenant_id),
                    task_family_id=f"tf_{i}",
                    candidate_id=f"candidate_{i}",
                    status="active",
                    policy={},
                    config_snapshot={},
                    created_at=now,
                    updated_at=now,
                )
            )
        db.commit()
    return ids


def test_dry_run_reports_counts_without_mutating(client, tmp_path, drain_waits) -> None:
    _seed_tenant_rows("tenant_a", count=3)
    target_url = f"sqlite+pysqlite:///{tmp_path / 'tenant_a.db'}"

    report = migrate_tenant_to_isolated(
        _admin("tenant_a"),
        connection_url=target_url,
        dry_run=True,
    )

    # Reports counts but does NOT register or flip tier.
    assert report["dry_run"] is True
    assert drain_waits == []
    assert report["tables"]["sessions"]["row_count"] == 3
    assert "tenant_a" not in store.tenant_databases
    with SessionLocal() as db:
        cfg = db.get(TenantConfigModel, "tenant_a")
    # Either no row yet (lazy) or status not flipped to isolated.
    if cfg is not None:
        assert cfg.isolation_tier != "isolated_data"


def test_migrate_copies_rows_registers_and_flips_tier(client, tmp_path, drain_waits, caplog) -> None:
    ids = _seed_tenant_rows("tenant_a", count=4)
    target_url = f"sqlite+pysqlite:///{tmp_path / 'tenant_a_iso.db'}"

    with caplog.at_level("INFO", logger="app.services.tenant_migration"):
        report = migrate_tenant_to_isolated(
            _admin("tenant_a"),
            connection_url=target_url,
        )

    assert report["dry_run"] is False
    assert drain_waits == [35]
    assert "35 seconds" in caplog.text
    assert "tenant_a" in caplog.text
    assert report["tables"]["sessions"]["row_count"] == 4

    # Registry row is present.
    with SessionLocal() as db:
        reg = db.get(TenantDatabaseRegistryModel, "tenant_a")
    assert reg is not None
    assert reg.connection_url == target_url

    # Tenant config flipped to isolated_data.
    with SessionLocal() as db:
        cfg = db.get(TenantConfigModel, "tenant_a")
    assert cfg is not None
    assert cfg.isolation_tier == "isolated_data"

    # The destination DB carries the rows; the shared engine still has
    # them (legacy intentionally — the cleanup step is a separate
    # operation per the runbook).
    from sqlalchemy import create_engine, select
    from app.db.base import Base

    target_engine = create_engine(target_url, future=True)
    Base.metadata.bind = target_engine
    with target_engine.connect() as conn:
        copied = list(conn.execute(select(SessionModel.id)).scalars())
    target_engine.dispose()
    assert sorted(copied) == sorted(ids)


def test_migrate_is_idempotent(client, tmp_path, drain_waits) -> None:
    _seed_tenant_rows("tenant_a", count=2)
    target_url = f"sqlite+pysqlite:///{tmp_path / 'tenant_a_iso.db'}"

    migrate_tenant_to_isolated(
        _admin("tenant_a"), connection_url=target_url
    )
    # Re-run should not raise and not double-insert.
    report = migrate_tenant_to_isolated(
        _admin("tenant_a"), connection_url=target_url
    )
    assert report["already_migrated"] is True
    assert drain_waits == [35, 35]
    # Destination still has only the original 2 rows.
    from sqlalchemy import create_engine, select

    target_engine = create_engine(target_url, future=True)
    with target_engine.connect() as conn:
        rows = list(conn.execute(select(SessionModel.id)).scalars())
    target_engine.dispose()
    assert len(rows) == 2


def test_interrupted_drain_cannot_report_success(client, tmp_path, monkeypatch, drain_waits):
    _seed_tenant_rows("tenant_a", count=1)
    target_url = f"sqlite+pysqlite:///{tmp_path / 'tenant_a_iso.db'}"

    def interrupted_wait(seconds):
        raise InterruptedError("drain interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(tenant_migration, "sleep", interrupted_wait)
        with pytest.raises(InterruptedError, match="drain interrupted"):
            migrate_tenant_to_isolated(_admin(), connection_url=target_url)

    report = migrate_tenant_to_isolated(_admin(), connection_url=target_url)
    assert report["already_migrated"] is True
    assert drain_waits == [35]


def test_migrate_emits_audit_entry(client, tmp_path) -> None:
    _seed_tenant_rows("tenant_a", count=1)
    target_url = f"sqlite+pysqlite:///{tmp_path / 'tenant_a_iso.db'}"

    store.audit_logs.clear()
    migrate_tenant_to_isolated(
        _admin("tenant_a"), connection_url=target_url
    )
    actions = [
        e["action"]
        for e in store.audit_logs
        if e.get("resource_type") == "tenant_config"
    ]
    assert "migrate_to_isolated" in actions


def test_migrate_rejects_empty_connection_url(client) -> None:
    with pytest.raises(TenantMigrationError):
        migrate_tenant_to_isolated(
            _admin("tenant_a"), connection_url=""
        )


def test_target_engine_enforces_sqlite_foreign_keys(tmp_path) -> None:
    """WS10 A3 finding R3-4: the engines the migration service builds for the
    destination must enforce declared FKs on SQLite, like every other engine —
    otherwise the copy (or a later create) can persist a dangling reference that
    routed connections then treat as FK-enforced data."""
    from sqlalchemy import text

    from app.services.tenant_migration import _build_target_engine

    engine = _build_target_engine(f"sqlite+pysqlite:///{tmp_path / 'fk.db'}")
    try:
        with engine.connect() as conn:
            assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
    finally:
        engine.dispose()


def test_migrate_of_child_before_parent_still_succeeds_under_fk(client, tmp_path) -> None:
    """Finding R3-4 guard: enforcing FKs on the copy engine must not break the
    copy when a child table (event_logs) is processed before its parent
    (sessions) — the copy inserts parents first so enforcement is satisfied."""
    ids = _seed_tenant_rows("tenant_a", count=1)
    session_id = ids[0]
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        db.add(
            EventLogModel(
                id=str(uuid4()),
                tenant_id="tenant_a",
                session_id=session_id,
                event_type="event_0",
                payload={},
                created_at=now,
                stream_position=1,
                occurred_at=now,
                schema_version="0.3.0",
                actor="system",
                producer_event_id=str(uuid4()),
            )
        )
        db.commit()

    target_url = f"sqlite+pysqlite:///{tmp_path / 'tenant_a_fk.db'}"
    report = migrate_tenant_to_isolated(_admin("tenant_a"), connection_url=target_url)
    assert report["tables"]["event_logs"]["row_count"] == 1

    # The child row landed in the destination with its parent present.
    from sqlalchemy import create_engine, select

    target_engine = create_engine(target_url, future=True)
    with target_engine.connect() as conn:
        copied_events = list(conn.execute(select(EventLogModel.id)).scalars())
        copied_sessions = list(conn.execute(select(SessionModel.id)).scalars())
    target_engine.dispose()
    assert len(copied_events) == 1
    assert session_id in copied_sessions


def test_migrate_copies_session_dependent_rows(client, tmp_path) -> None:
    """event_logs and other session-derived tables must travel with sessions."""
    ids = _seed_tenant_rows("tenant_a", count=1)
    session_id = ids[0]
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        for i in range(2):
            db.add(
                EventLogModel(
                    id=str(uuid4()),
                    tenant_id="tenant_a",
                    session_id=session_id,
                    event_type=f"event_{i}",
                    payload={},
                    created_at=now,
                    stream_position=i + 1,
                    occurred_at=now,
                    schema_version="0.3.0",
                    actor="system",
                    producer_event_id=str(uuid4()),
                )
            )
        db.commit()

    target_url = f"sqlite+pysqlite:///{tmp_path / 'tenant_a_iso.db'}"
    report = migrate_tenant_to_isolated(
        _admin("tenant_a"), connection_url=target_url
    )
    assert report["tables"]["event_logs"]["row_count"] == 2
