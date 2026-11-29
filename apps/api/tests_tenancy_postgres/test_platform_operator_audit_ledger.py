from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import ProgrammingError


def _insert_row(engine: Engine, *, row_id: str, prev_hash: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO platform_operator_audit_logs (
                    id, actor_subject, action, outcome, target_tenant_id,
                    request_id, created_at, prev_hash, entry_hash
                ) VALUES (
                    :id, 'operator_1', 'test_action', 'success', NULL,
                    :request_id, :created_at, :prev_hash, :entry_hash
                )
                """
            ),
            {
                "id": row_id,
                "request_id": f"request-{row_id}",
                "created_at": datetime.now(timezone.utc),
                "prev_hash": prev_hash,
                "entry_hash": row_id.rjust(64, "0"),
            },
        )


def _clear_ledger(owner_engine: Engine) -> None:
    with owner_engine.begin() as conn:
        conn.execute(text("DELETE FROM platform_operator_audit_logs"))


def _set_tenant(conn, tenant_id: str) -> None:
    conn.execute(
        text("SELECT set_config('app.current_tenant_id', :tenant_id, true)"),
        {"tenant_id": tenant_id},
    )


@pytest.mark.tenancy
@pytest.mark.postgres
def test_platform_operator_ledger_is_global_shared_without_rls(
    owner_engine: Engine,
) -> None:
    _clear_ledger(owner_engine)
    _insert_row(owner_engine, row_id="global-ledger-1", prev_hash="GENESIS")

    with owner_engine.connect() as conn:
        rls_enabled = conn.execute(
            text(
                "SELECT relrowsecurity FROM pg_class "
                "WHERE oid = 'platform_operator_audit_logs'::regclass"
            )
        ).scalar_one()
        count = conn.execute(
            text("SELECT count(*) FROM platform_operator_audit_logs")
        ).scalar_one()
    assert rls_enabled is False
    assert count == 1


@pytest.mark.tenancy
@pytest.mark.postgres
def test_runtime_role_can_append_but_cannot_update_or_delete_operator_ledger(
    owner_engine: Engine,
    runtime_engine: Engine,
) -> None:
    _clear_ledger(owner_engine)
    _insert_row(runtime_engine, row_id="append-only-1", prev_hash="GENESIS")

    with runtime_engine.connect() as conn:
        with pytest.raises(ProgrammingError, match="permission denied"):
            conn.execute(
                text(
                    "UPDATE platform_operator_audit_logs "
                    "SET outcome = 'tampered' WHERE id = 'append-only-1'"
                )
            )
            conn.commit()

    with runtime_engine.connect() as conn:
        with pytest.raises(ProgrammingError, match="permission denied"):
            conn.execute(
                text(
                    "DELETE FROM platform_operator_audit_logs "
                    "WHERE id = 'append-only-1'"
                )
            )
            conn.commit()


@pytest.mark.tenancy
@pytest.mark.postgres
def test_operator_ledger_target_tenant_does_not_create_tenant_data_access(
    owner_engine: Engine,
    runtime_engine: Engine,
) -> None:
    _clear_ledger(owner_engine)
    with owner_engine.connect() as conn, conn.begin():
        _set_tenant(conn, "tenant_operator_target_b")
        conn.execute(
            text(
                """
                INSERT INTO audit_logs (
                    id, tenant_id, actor_role, action, resource_type,
                    resource_id, metadata, prev_hash, entry_hash, created_at
                ) VALUES (
                    'tenant-b-private-audit', 'tenant_operator_target_b',
                    'admin', 'private',
                    'test', 'tenant-b-resource', '{}'::json, 'GENESIS',
                    :tenant_entry_hash, :created_at
                )
                """
            ),
            {
                "created_at": datetime.now(timezone.utc),
                "tenant_entry_hash": "e" * 64,
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO platform_operator_audit_logs (
                    id, actor_subject, action, outcome, target_tenant_id,
                    request_id, created_at, prev_hash, entry_hash
                ) VALUES (
                    'target-only-1', 'operator_1', 'test_action', 'denied',
                    'tenant_operator_target_b', 'request-target-only', :created_at,
                    'GENESIS', :entry_hash
                )
                """
            ),
            {
                "created_at": datetime.now(timezone.utc),
                "entry_hash": "f" * 64,
            },
        )

    with runtime_engine.connect() as conn, conn.begin():
        _set_tenant(conn, "tenant_operator_target_a")
        tenant_owned_count = conn.execute(
            text("SELECT count(*) FROM audit_logs WHERE id = 'tenant-b-private-audit'")
        ).scalar_one()

    assert tenant_owned_count == 0
