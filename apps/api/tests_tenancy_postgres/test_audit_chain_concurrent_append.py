"""Concurrent audit appends form one monotonic per-tenant chain."""

from __future__ import annotations

import threading
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.models.events import AuditLogModel
from app.repositories.sql_store_domains.audit import SQLAuditLogList


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]

_REPLICA_COUNT = 6
_ENTRIES_PER_REPLICA = 25


def test_concurrent_replicas_append_one_linear_monotonic_tenant_chain(
    migrated_database_url: str,
) -> None:
    tenant_id = f"tenant_audit_concurrent_{uuid4().hex[:8]}"
    engines = [create_engine(migrated_database_url, future=True) for _ in range(_REPLICA_COUNT)]
    audit_logs = [
        SQLAuditLogList(
            session_factory=sessionmaker(bind=engine, future=True),
        )
        for engine in engines
    ]
    barrier = threading.Barrier(_REPLICA_COUNT)
    errors: list[BaseException] = []

    def append_entries(replica_id: int) -> None:
        try:
            barrier.wait(timeout=10)
            for entry_index in range(_ENTRIES_PER_REPLICA):
                audit_logs[replica_id].append(
                    {
                        "tenant_id": tenant_id,
                        "actor_role": "candidate",
                        "action": "concurrent_test",
                        "resource_type": "test_entry",
                        "resource_id": f"{replica_id}-{entry_index}",
                    }
                )
        except BaseException as exc:  # Surface thread failures.
            errors.append(exc)

    threads = [threading.Thread(target=append_entries, args=(replica_id,)) for replica_id in range(_REPLICA_COUNT)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    try:
        assert not errors, f"audit appender(s) failed: {errors}"
        with sessionmaker(bind=engines[0], future=True)() as db:
            rows = (
                db.execute(
                    select(AuditLogModel)
                    .where(AuditLogModel.tenant_id == tenant_id)
                    .order_by(AuditLogModel.created_at, AuditLogModel.id)
                )
                .scalars()
                .all()
            )

        assert len(rows) == _REPLICA_COUNT * _ENTRIES_PER_REPLICA
        assert rows[0].prev_hash == "GENESIS"
        assert all(row.prev_hash == previous.entry_hash for previous, row in zip(rows, rows[1:], strict=False))
        assert all(row.created_at > previous.created_at for previous, row in zip(rows, rows[1:], strict=False))
    finally:
        for engine in engines:
            engine.dispose()
