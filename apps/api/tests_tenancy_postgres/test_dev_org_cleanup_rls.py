"""Dev org cleanup under the runtime role (no BYPASSRLS, forced RLS).

``POST /v1/dev/organizations/cleanup`` runs ``cleanup_dev_organizations`` in the
API process, which connects as the runtime role and sets no principal. These
tests drive the same helpers under that role, scoped to tenants created here,
so they never delete rows that other tests in the session own.
"""

import os
import subprocess
import sys
import textwrap
from uuid import uuid4

import pytest
from sqlalchemy import text

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def _run_as_runtime(script: str, migrated_database_url: str, runtime_role_url: str, **extra: str):
    env = {
        **os.environ,
        "AIW_DATABASE_URL": runtime_role_url,
        "AIW_DATABASE_OWNER_URL": migrated_database_url,
        "AIW_DEV_PORTAL_ENABLED": "true",
        "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
        "AIW_MODEL_PROVIDER": "smoke",
        "AIW_LITELLM_BASE_URL": "https://litellm.local/v1",
        "AIW_LITELLM_API_KEY": "sk-tenancy-test",
        "AIW_SESSION_EXECUTOR_BACKEND": "local_subprocess",
        "PYTHONPATH": os.pathsep.join(["apps/api", "apps/api/tests", os.environ.get("PYTHONPATH", "")]),
        **extra,
    }
    return subprocess.run([sys.executable, "-c", textwrap.dedent(script)], env=env, capture_output=True, text=True)


def _tenant_config_count(owner_engine, tenant_id: str) -> int:
    with owner_engine.connect() as conn, conn.begin():
        conn.execute(text("SELECT set_config('app.current_tenant_id', :v, true)"), {"v": tenant_id})
        return conn.execute(
            text("SELECT count(*) FROM tenant_configs WHERE tenant_id = :t"), {"t": tenant_id}
        ).scalar_one()


def _drop_tenant(owner_engine, tenant_id: str) -> None:
    # Other tests in the session walk organizations and tenant_configs; leave neither half behind.
    with owner_engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.current_tenant_id', :v, true)"), {"v": tenant_id})
        conn.execute(text("DELETE FROM tenant_configs WHERE tenant_id = :t"), {"t": tenant_id})
        conn.execute(text("DELETE FROM organizations WHERE id = :t"), {"t": tenant_id})


def test_cleanup_discovers_orphan_tenant_rows_under_runtime_role(
    migrated_database_url, runtime_role_url, owner_engine
):
    orphan = f"orphan_{uuid4().hex[:8]}"
    seed = _run_as_runtime(
        """
        import os
        from app.services.org_directory import ensure_organization
        ensure_organization(os.environ["ORPHAN"])
        """,
        migrated_database_url,
        runtime_role_url,
        ORPHAN=orphan,
    )
    assert seed.returncode == 0, seed.stdout + seed.stderr
    try:
        with owner_engine.begin() as conn:
            conn.execute(text("DELETE FROM organizations WHERE id = :t"), {"t": orphan})
        assert _tenant_config_count(owner_engine, orphan) == 1

        probe = _run_as_runtime(
            """
            import json
            from app.services.dev_org_cleanup import _tenant_ids_targeted_for_cleanup
            print(json.dumps(_tenant_ids_targeted_for_cleanup(removed_org_ids=[])))
            """,
            migrated_database_url,
            runtime_role_url,
        )
    finally:
        _drop_tenant(owner_engine, orphan)
    assert probe.returncode == 0, probe.stdout + probe.stderr
    assert orphan in probe.stdout, (
        f"cleanup discovery under the runtime role does not see orphan tenant {orphan}: {probe.stdout}"
    )


def test_cleanup_deletes_tenant_rows_under_runtime_role(
    migrated_database_url, runtime_role_url, owner_engine
):
    tenant = f"cleanup_{uuid4().hex[:8]}"
    result = _run_as_runtime(
        """
        import os
        from app.db.session import SessionLocal
        from app.services.dev_org_cleanup import _delete_tenant_scoped_rows
        from app.services.org_directory import ensure_organization
        tenant = os.environ["TENANT"]
        ensure_organization(tenant)
        with SessionLocal() as db:
            _delete_tenant_scoped_rows(db, [tenant])
            db.commit()
        """,
        migrated_database_url,
        runtime_role_url,
        TENANT=tenant,
    )
    try:
        assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
        assert _tenant_config_count(owner_engine, tenant) == 0, (
            f"tenant_configs row for {tenant} survived cleanup under the runtime role"
        )
    finally:
        _drop_tenant(owner_engine, tenant)


def test_cleanup_discovery_refuses_owner_role_that_cannot_bypass_rls(
    migrated_database_url, runtime_role_url
):
    probe = _run_as_runtime(
        """
        from app.services.dev_org_cleanup import _tenant_ids_targeted_for_cleanup
        print(_tenant_ids_targeted_for_cleanup(removed_org_ids=[]))
        """,
        migrated_database_url,
        runtime_role_url,
        AIW_DATABASE_OWNER_URL=runtime_role_url,
    )
    assert probe.returncode != 0, probe.stdout
    assert "DevOrgCleanupError" in probe.stderr and "BYPASSRLS" in probe.stderr, probe.stderr[-2000:]


def _seed_event_row(owner_engine, tenant_id: str) -> str:
    """Seed one event_logs row, which the runtime role may not delete (append-only)."""
    event_id = str(uuid4())
    with owner_engine.begin() as conn:
        # Skip the session FK; the row only has to exist for the tenant.
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        conn.execute(
            text(
                "INSERT INTO event_logs (id, session_id, event_type, payload, created_at, tenant_id, "
                "stream_position, occurred_at, schema_version, actor, producer_event_id) VALUES "
                "(:id, 'missing-session', 'probe', '{}', now(), :tenant, 1, now(), '1', 'system', :id)"
            ),
            {"id": event_id, "tenant": tenant_id},
        )
    return event_id


def _drop_event_row(owner_engine, event_id: str) -> None:
    with owner_engine.begin() as conn:
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        conn.execute(text("DELETE FROM event_logs WHERE id = :id"), {"id": event_id})


def test_cleanup_refuses_tenant_rows_the_runtime_role_cannot_delete(
    migrated_database_url, runtime_role_url, owner_engine
):
    tenant = f"events_{uuid4().hex[:8]}"
    event_id = _seed_event_row(owner_engine, tenant)
    try:
        result = _run_as_runtime(
            """
            import os
            from app.db.session import SessionLocal
            from app.services.dev_org_cleanup import _delete_tenant_scoped_rows
            with SessionLocal() as db:
                _delete_tenant_scoped_rows(db, [os.environ["TENANT"]])
            """,
            migrated_database_url,
            runtime_role_url,
            TENANT=tenant,
        )
    finally:
        _drop_event_row(owner_engine, event_id)
    assert result.returncode != 0, result.stdout
    assert "DevOrgCleanupError" in result.stderr and "event_logs" in result.stderr, result.stderr[-2000:]


def test_failed_cleanup_keeps_every_tenant_and_a_rerun_finishes(
    migrated_database_url, runtime_role_url, owner_engine
):
    suffix = uuid4().hex[:8]
    first, blocked, user_id = f"atomic_a_{suffix}", f"atomic_b_{suffix}", f"atomic_user_{suffix}"
    ids = {"first": first, "blocked": blocked, "user": user_id, "assignment": str(uuid4()), "slug": f"atomic-{suffix}"}
    remove = """
        import os
        from app.services import dev_org_cleanup
        if os.environ.get("FAIL_AFTER_USER_DELETE"):
            remove_users = dev_org_cleanup._remove_orphaned_users

            def remove_users_then_fail(db, candidate_user_ids):
                remove_users(db, candidate_user_ids)
                raise RuntimeError("injected failure after organization and user deletes")

            dev_org_cleanup._remove_orphaned_users = remove_users_then_fail
        tenants = [os.environ["FIRST"], os.environ["BLOCKED"]]
        print(dev_org_cleanup._remove_tenants(tenant_ids=tenants, removed_org_ids=tenants))
        """

    def run_remove(**extra: str):
        return _run_as_runtime(
            remove, migrated_database_url, runtime_role_url, FIRST=first, BLOCKED=blocked, **extra
        )

    def surviving() -> tuple[int, int, int, int, int]:
        with owner_engine.connect() as conn:
            counts = conn.execute(
                text(
                    "SELECT (SELECT count(*) FROM organizations WHERE id IN (:first, :blocked)), "
                    "(SELECT count(*) FROM memberships WHERE tenant_id = :first), "
                    "(SELECT count(*) FROM users WHERE id = :user), "
                    "(SELECT count(*) FROM scenario_assignments WHERE id = :assignment)"
                ),
                ids,
            ).one()
        return (*counts, _tenant_config_count(owner_engine, first))

    seed = _run_as_runtime(
        """
        import os
        from app.services.org_directory import ensure_membership, ensure_organization, ensure_user
        ensure_organization(os.environ["FIRST"])
        ensure_organization(os.environ["BLOCKED"])
        ensure_user(os.environ["USER_ID"], email=f"{os.environ['USER_ID']}@cleanup.test")
        ensure_membership(organization_id=os.environ["FIRST"], user_id=os.environ["USER_ID"], role="admin")
        """,
        migrated_database_url,
        runtime_role_url,
        FIRST=first,
        BLOCKED=blocked,
        USER_ID=user_id,
    )
    assert seed.returncode == 0, seed.stdout + seed.stderr
    with owner_engine.begin() as conn:
        # scenario_assignments comes before event_logs in the reversed metadata order, so the
        # event_logs failure happens after this row is deleted. Skip the family and run FKs.
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        conn.execute(
            text(
                "INSERT INTO scenario_assignments (id, tenant_id, scenario_id, scenario_slug, scenario_name, "
                "source_version, task_family_id, run_id, task_count, assigned_by, assigned_at, idempotency_key) "
                "VALUES (:assignment, :first, 'registration', :slug, 'Atomic', 1, 'family', 'run', 1, "
                "'operator', now(), :assignment)"
            ),
            ids,
        )
    event_id = _seed_event_row(owner_engine, blocked)
    try:
        failed = run_remove()
        assert failed.returncode != 0, failed.stdout
        assert "DevOrgCleanupError" in failed.stderr and "event_logs" in failed.stderr, failed.stderr[-2000:]
        assert surviving() == (2, 1, 1, 1, 1)

        _drop_event_row(owner_engine, event_id)
        failed_late = run_remove(FAIL_AFTER_USER_DELETE="1")
        assert failed_late.returncode != 0, failed_late.stdout
        assert "injected failure after organization and user deletes" in failed_late.stderr, failed_late.stderr[-2000:]
        assert surviving() == (2, 1, 1, 1, 1)

        rerun = run_remove()
        assert rerun.returncode == 0, rerun.stdout[-2000:] + rerun.stderr[-2000:]
        assert user_id in rerun.stdout
        assert surviving() == (0, 0, 0, 0, 0)
    finally:
        _drop_event_row(owner_engine, event_id)
        with owner_engine.begin() as conn:
            conn.execute(text("SET LOCAL session_replication_role = replica"))
            conn.execute(text("DELETE FROM scenario_assignments WHERE id = :assignment"), ids)
            conn.execute(text("DELETE FROM memberships WHERE tenant_id IN (:first, :blocked)"), ids)
            conn.execute(text("DELETE FROM users WHERE id = :user"), ids)
        _drop_tenant(owner_engine, first)
        _drop_tenant(owner_engine, blocked)


def test_cleanup_discovery_owner_engine_keeps_bounded_timeouts(migrated_database_url, runtime_role_url):
    probe = _run_as_runtime(
        """
        from sqlalchemy import text
        from app.services.dev_org_cleanup import _all_tenants_session
        with _all_tenants_session() as db:
            print(db.execute(text(
                "SELECT current_setting('statement_timeout') || ' ' || current_setting('lock_timeout') "
                "|| ' ' || current_setting('idle_in_transaction_session_timeout')"
            )).scalar_one())
        """,
        migrated_database_url,
        runtime_role_url,
        AIW_DATABASE_STATEMENT_TIMEOUT_MS="4321",
        AIW_DATABASE_LOCK_TIMEOUT_MS="1234",
        AIW_DATABASE_IDLE_TRANSACTION_TIMEOUT_MS="5678",
    )
    assert probe.returncode == 0, probe.stdout + probe.stderr
    assert probe.stdout.strip() == "4321ms 1234ms 5678ms"
