"""The tenant-local audit hash-chain must not fork under concurrent writers.

A per-tenant transaction-scoped advisory lock serializes all appends from
before the tail read through commit. The UNIQUE(tenant_id, prev_hash)
constraint rejects a stale insert, and the error reaches the caller.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError

from app.db.session import SessionLocal
from app.models.events import AuditLogModel
from app.repositories.sql_store_domains.audit import SQLAuditLogList

_BASE = datetime(2026, 6, 20, 12, 0, 0, tzinfo=timezone.utc)


def _entries(tenant_id: str) -> list[dict]:
    with SessionLocal() as db:
        rows = (
            db.execute(
                select(AuditLogModel)
                .where(AuditLogModel.tenant_id == tenant_id)
                .order_by(AuditLogModel.created_at.asc(), AuditLogModel.id.asc())
            )
            .scalars()
            .all()
        )
        return [
            {"id": r.id, "prev_hash": r.prev_hash, "entry_hash": r.entry_hash, "created_at": r.created_at}
            for r in rows
        ]


def _payload(tenant_id: str, i: int, created_at: datetime | None = None) -> dict:
    return {
        "tenant_id": tenant_id, "actor_role": "admin", "action": "t",
        "resource_type": "x", "resource_id": str(i), "metadata": {},
        "created_at": (created_at or _BASE + timedelta(seconds=i)).isoformat(),
    }


def test_duplicate_prev_hash_is_rejected_by_the_database(client) -> None:
    """Two entries sharing a (tenant_id, prev_hash) IS a fork. The DB rejects it.

    (The ``client`` fixture builds the schema — incl. the new unique constraint —
    on the shared engine that SessionLocal binds to.)"""
    tenant_id = f"tenant_fork_dup_{uuid4().hex}"
    with SessionLocal() as db:
        db.add(
            AuditLogModel(
                id=str(uuid4()), tenant_id=tenant_id, actor_role="admin", action="t",
                resource_type="x", resource_id="1", metadata_json={},
                prev_hash="GENESIS", entry_hash="a" * 16, created_at=_BASE,
            )
        )
        db.commit()
    with SessionLocal() as db:
        db.add(
            AuditLogModel(
                id=str(uuid4()), tenant_id=tenant_id, actor_role="admin", action="t",
                resource_type="x", resource_id="2", metadata_json={},
                prev_hash="GENESIS", entry_hash="b" * 16, created_at=_BASE,
            )
        )
        with pytest.raises(IntegrityError):
            db.commit()


def test_stale_tail_fails_loudly_without_retry(client, monkeypatch) -> None:
    """A writer that somehow read a stale tail must surface the conflict, not
    silently re-chain: the advisory lock is the guarantee, the constraint the backstop."""
    tenant_id = f"tenant_fork_stale_{uuid4().hex}"
    audit = SQLAuditLogList(session_factory=SessionLocal)
    audit.append(_payload(tenant_id, 1))  # GENESIS -> e1
    audit.append(_payload(tenant_id, 2))  # e1 -> e2
    assert len(_entries(tenant_id)) == 2

    calls = {"n": 0}

    def _stale_read(db, tid):
        calls["n"] += 1
        stale = (
            db.execute(
                select(AuditLogModel)
                .where(AuditLogModel.tenant_id == tid)
                .order_by(AuditLogModel.created_at.asc(), AuditLogModel.id.asc())
            )
            .scalars()
            .first()  # oldest = e1 = stale tail
        )
        return stale, stale

    monkeypatch.setattr(audit, "_read_tail", _stale_read)
    with pytest.raises(IntegrityError):
        audit.append(_payload(tenant_id, 3))

    assert calls["n"] == 1, "no retry: a stale tail is a loud failure"
    assert len(_entries(tenant_id)) == 2, "the losing write must not land as a fork"


def test_append_follows_chain_links_past_an_older_stamped_tail(client) -> None:
    tenant_id = f"tenant_fork_older_tail_{uuid4().hex}"
    e1_hash = "a" * 16
    e2_hash = "b" * 16
    e3_hash = "c" * 16
    with SessionLocal() as db:
        db.add_all(
            [
                AuditLogModel(
                    id=str(uuid4()), tenant_id=tenant_id, actor_role="admin", action="t",
                    resource_type="x", resource_id="1", metadata_json={},
                    prev_hash="GENESIS", entry_hash=e1_hash,
                    created_at=_BASE + timedelta(seconds=1),
                ),
                AuditLogModel(
                    id=str(uuid4()), tenant_id=tenant_id, actor_role="admin", action="t",
                    resource_type="x", resource_id="2", metadata_json={},
                    prev_hash=e1_hash, entry_hash=e2_hash,
                    created_at=_BASE + timedelta(seconds=2),
                ),
                AuditLogModel(
                    id=str(uuid4()), tenant_id=tenant_id, actor_role="admin", action="t",
                    resource_type="x", resource_id="3", metadata_json={},
                    prev_hash=e2_hash, entry_hash=e3_hash, created_at=_BASE,
                ),
            ]
        )
        db.commit()

    reads = []
    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("SELECT") and "FROM audit_logs" in statement:
            reads.append(cursor.rowcount)

    engine = SessionLocal.kw["bind"]
    event.listen(engine, "after_cursor_execute", capture)
    try:
        SQLAuditLogList(session_factory=SessionLocal).append(
            _payload(tenant_id, 4, created_at=_BASE + timedelta(seconds=1, microseconds=500_000))
        )
    finally:
        event.remove(engine, "after_cursor_execute", capture)

    entries = _entries(tenant_id)
    assert len(entries) == 4
    assert entries[-1]["prev_hash"] == e3_hash
    assert entries[-1]["created_at"] == _BASE + timedelta(seconds=2, microseconds=1)
    assert reads and max(reads) == 1


def test_created_at_is_clamped_above_the_tail(client) -> None:
    """The tail is read by created_at, so an entry stamped earlier than the tail
    (replica clock skew) is moved just past it to keep the chain order monotonic."""
    tenant_id = f"tenant_fork_clamp_{uuid4().hex}"
    audit = SQLAuditLogList(session_factory=SessionLocal)
    audit.append(_payload(tenant_id, 1))
    audit.append(_payload(tenant_id, 2))
    audit.append(_payload(tenant_id, 3, created_at=_BASE))  # earlier than e2

    entries = _entries(tenant_id)
    assert [e["prev_hash"] for e in entries] == ["GENESIS", entries[0]["entry_hash"], entries[1]["entry_hash"]]
    assert entries[2]["created_at"] == entries[1]["created_at"] + timedelta(microseconds=1)
