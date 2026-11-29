"""The tenant settings save writes only its own columns under the config row lock.

Each race pauses the first operation right after its first read of
``tenant_configs`` and starts a second operation in another thread. The race
records whether a backend of the second operation waited on the paused
backend's lock (``pg_blocking_pids``), then lets the first operation finish.
The second operation's value must survive.
"""

from __future__ import annotations

import threading
import time

import pytest
from sqlalchemy import create_engine, event, text

from app.core.security import UserContext
from app.db.session import SessionLocal, engine
from app.models.organizations import TenantConfigModel, TenantPublicProfileModel
from app.schemas.tenancy import TenantConfigUpdateRequest
from app.services import tenant_config as tenant_config_service
from app.services.tenant_config import get_public_profile, update_tenant_config
from app.services.tenant_migration import migrate_tenant_to_isolated

ADMIN = UserContext(user_id="admin_1", organization_id="tenant_a", role="admin", org_slug="tenant-a")


def _blocked_by(blocker_pid: int, waiter_pids: set[int]) -> bool:
    with engine.connect() as conn:
        waiting = conn.scalars(
            text("SELECT pid FROM pg_stat_activity WHERE :blocker = ANY(pg_blocking_pids(pid))"),
            {"blocker": blocker_pid},
        )
        return bool(set(waiting) & waiter_pids)


def _race(first, second) -> dict:
    """Pause ``first`` after its first config read while ``second`` runs; record the lock wait."""
    read_done, resume = threading.Event(), threading.Event()
    outcome: dict = {"second_pids": set(), "blocked": False}

    def track(conn, cursor, statement, params, context, executemany):
        if threading.current_thread() is outcome.get("second_thread"):
            outcome["second_pids"].add(cursor.connection.info.backend_pid)

    def pause(conn, cursor, statement, params, context, executemany):
        if (threading.current_thread() is outcome.get("first_thread") and not read_done.is_set()
                and statement.lstrip().upper().startswith("SELECT") and "tenant_configs" in statement):
            outcome["first_pid"] = cursor.connection.info.backend_pid
            read_done.set()
            outcome["pause_expired"] = not resume.wait(60)

    def run(name, call):
        try:
            outcome[name] = call()
        except Exception as exc:  # the test asserts on the stored exception
            outcome[name] = exc

    first_thread = threading.Thread(target=run, args=("first", first))
    second_thread = threading.Thread(target=run, args=("second", second))
    outcome.update(first_thread=first_thread, second_thread=second_thread)
    listeners = [("before_cursor_execute", track), ("after_cursor_execute", pause)]
    try:
        for name, listener in listeners:
            event.listen(engine, name, listener)
        try:
            first_thread.start()
            assert read_done.wait(10), "the first operation never read tenant_configs"
            second_thread.start()
            deadline = time.monotonic() + 15
            # Locked code makes the second operation wait on the paused backend; unlocked code lets it finish.
            while second_thread.is_alive() and not outcome["blocked"]:
                assert time.monotonic() < deadline, "the second operation neither finished nor waited on the lock"
                outcome["blocked"] = _blocked_by(outcome["first_pid"], outcome["second_pids"])
                time.sleep(0.05)
        finally:
            resume.set()
            for thread in (first_thread, second_thread):
                if thread.ident is not None:
                    thread.join(30)
    finally:
        for name, listener in listeners:
            if event.contains(engine, name, listener):
                event.remove(engine, name, listener)
    assert not first_thread.is_alive() and not second_thread.is_alive()
    assert not outcome.get("pause_expired")
    return outcome


def _row() -> TenantConfigModel:
    with SessionLocal() as db:
        row = db.get(TenantConfigModel, "tenant_a")
        db.expunge(row)
        return row


def _execute(sql: str) -> None:
    with SessionLocal() as db:
        db.execute(text(sql))
        db.commit()


@pytest.mark.parametrize("payload", [
    {"data_residency": "eu"},
    {"data_residency": "eu", "isolation_tier": "shared"},
])
def test_settings_save_keeps_a_tier_flip_committed_after_its_read(client, tmp_path, payload):
    from app.db.router import clear_engine_cache

    target = f"sqlite+pysqlite:///{tmp_path / 'isolated.db'}"
    try:
        outcome = _race(
            lambda: update_tenant_config(ADMIN, TenantConfigUpdateRequest(**payload)),
            lambda: migrate_tenant_to_isolated(ADMIN, connection_url=target),
        )
    finally:
        clear_engine_cache()
    # The save holds the row lock first, so it commits first and the flip follows it.
    assert not isinstance(outcome["first"], Exception), outcome["first"]
    assert not isinstance(outcome["second"], Exception), outcome["second"]
    row = _row()
    assert (row.isolation_tier, row.data_residency, row.config_version) == ("isolated_data", "eu", 3)
    assert outcome["blocked"]


@pytest.mark.parametrize("column,sql,expected", [
    ("portal_features", "UPDATE tenant_configs SET portal_features = ARRAY['team'] WHERE tenant_id = 'tenant_a'", ["team"]),
    ("schema_version", "UPDATE tenant_configs SET schema_version = 'v2' WHERE tenant_id = 'tenant_a'", "v2"),
])
def test_settings_save_does_not_write_columns_it_does_not_own(client, column, sql, expected):
    outcome = _race(
        lambda: update_tenant_config(ADMIN, TenantConfigUpdateRequest(data_residency="eu")),
        lambda: _execute(sql),
    )
    assert not isinstance(outcome["first"], Exception), outcome["first"]
    row = _row()
    assert getattr(row, column) == expected
    assert row.data_residency == "eu"
    assert outcome["blocked"]


def test_concurrent_settings_saves_keep_both_changes_and_versions(client):
    outcome = _race(
        lambda: update_tenant_config(ADMIN, TenantConfigUpdateRequest(data_residency="eu")),
        lambda: update_tenant_config(ADMIN, TenantConfigUpdateRequest(review_policy={"double_blind": True})),
    )
    versions = sorted(result.config_version for result in (outcome["first"], outcome["second"]))
    assert versions == [2, 3]
    row = _row()
    assert (row.data_residency, row.review_policy, row.config_version) == ("eu", {"double_blind": True}, 3)
    assert outcome["blocked"]


def test_profile_mirror_commits_with_the_settings_save(client, monkeypatch):
    refresh = tenant_config_service._refresh_public_profile

    def refresh_then_fail(*args):
        refresh(*args)
        raise RuntimeError("profile mirror failed")

    monkeypatch.setattr(tenant_config_service, "_refresh_public_profile", refresh_then_fail)
    with pytest.raises(RuntimeError, match="profile mirror failed"):
        update_tenant_config(ADMIN, TenantConfigUpdateRequest(branding={"display_name": "Renamed"}))
    row = _row()
    assert (row.config_version, row.branding.get("display_name")) == (1, None)
    with SessionLocal() as db:
        profile = db.get(TenantPublicProfileModel, "tenant_a")
        assert profile is None or profile.display_name != "Renamed"


def test_settings_save_completes_on_a_single_connection_pool(client):
    single = create_engine(engine.url, pool_size=1, max_overflow=0, pool_timeout=2)
    SessionLocal.configure(bind=single)
    try:
        saved = update_tenant_config(ADMIN, TenantConfigUpdateRequest(branding={"display_name": "Renamed"}))
    finally:
        SessionLocal.configure(bind=engine)
        single.dispose()
    assert saved.config_version == 2
    with SessionLocal() as db:
        assert db.get(TenantPublicProfileModel, "tenant_a").display_name == "Renamed"


def test_profile_backfill_does_not_overwrite_a_newer_save(client):
    _execute("DELETE FROM tenant_public_profiles WHERE tenant_id = 'tenant_a'")
    outcome = _race(
        lambda: get_public_profile("tenant_a"),
        lambda: update_tenant_config(ADMIN, TenantConfigUpdateRequest(branding={"display_name": "Renamed"})),
    )
    assert not isinstance(outcome["first"], Exception), outcome["first"]
    assert not isinstance(outcome["second"], Exception), outcome["second"]
    with SessionLocal() as db:
        assert db.get(TenantPublicProfileModel, "tenant_a").display_name == "Renamed"
    assert outcome["blocked"]


def _hold_share_lock() -> None:
    with SessionLocal() as db:
        db.execute(text("SELECT tenant_id FROM tenant_configs WHERE tenant_id = 'tenant_a' FOR SHARE"))


def test_profile_backfill_does_not_wait_behind_a_share_lock(client):
    _execute("DELETE FROM tenant_public_profiles WHERE tenant_id = 'tenant_a'")
    outcome = _race(_hold_share_lock, lambda: get_public_profile("tenant_a"))
    assert not outcome["blocked"]
    assert outcome["second"].display_name == "Tenant A"


def test_concurrent_profile_backfills_both_succeed(client):
    _execute("DELETE FROM tenant_public_profiles WHERE tenant_id = 'tenant_a'")
    outcome = _race(lambda: get_public_profile("tenant_a"), lambda: get_public_profile("tenant_a"))
    assert not outcome["blocked"]
    assert [outcome[name].display_name for name in ("first", "second")] == ["Tenant A", "Tenant A"]
