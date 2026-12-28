from __future__ import annotations

from collections.abc import Iterator
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, select, text
from sqlalchemy.orm import sessionmaker

from app.core.audit_hash import compute_audit_entry_hash
from app.models.events import (
    AuditLogModel,
)
from app.repositories.sql_store_domains.values import _now


# The class id namespaces the audit-chain transaction-scoped advisory lock.
_AUDIT_CHAIN_LOCK_CLASS = 17
_READ_BATCH = 1000
_READ_COLUMNS = (
    AuditLogModel.id, AuditLogModel.tenant_id, AuditLogModel.actor_role, AuditLogModel.action,
    AuditLogModel.resource_type, AuditLogModel.resource_id, AuditLogModel.metadata_json,
    AuditLogModel.prev_hash, AuditLogModel.entry_hash, AuditLogModel.created_at,
)


class SQLAuditLogList:
    def __init__(self, *, session_factory: sessionmaker) -> None:
        self._session_factory = session_factory

    def _read_tail(
        self, db: Any, tenant_id: str
    ) -> tuple[AuditLogModel | None, AuditLogModel | None]:
        """Return the newest-stamped row and the link-followed chain tail.

        Rows written before per-tenant append locking can have an older stamp
        than the row they chain onto, so follow unique successor links to the tail.
        """
        newest = (
            db.execute(
                select(AuditLogModel)
                .where(AuditLogModel.tenant_id == tenant_id)
                .order_by(AuditLogModel.created_at.desc(), AuditLogModel.id.desc())
                .limit(1)
            )
            .scalars()
            .first()
        )
        tail = newest
        while tail is not None:
            successor = (
                db.execute(
                    select(AuditLogModel).where(
                        AuditLogModel.tenant_id == tenant_id,
                        AuditLogModel.prev_hash == tail.entry_hash,
                    ).limit(1)
                )
                .scalars()
                .first()
            )
            if successor is None:
                break
            tail = successor
        return newest, tail

    def append(self, payload: dict[str, Any]) -> None:
        with self._session_factory() as db:
            self.append_in_session(db, payload)
            db.commit()

    def append_in_session(self, db, payload: dict[str, Any]) -> None:
        created_at = payload.get("created_at")
        if isinstance(created_at, str):
            created_at = datetime.fromisoformat(created_at)
        if created_at is None:
            created_at = _now()
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        created_at = created_at.astimezone(timezone.utc)

        tenant_id = payload["tenant_id"]
        entry_id = str(payload.get("id") or uuid4())
        metadata = deepcopy(payload.get("metadata", {}))

        # PostgreSQL locks the tenant chain. SQLite uses its database write lock.
        if db.get_bind().dialect.name == "postgresql":
            db.execute(
                text("SELECT pg_advisory_xact_lock(:class_id, hashtext(:tenant_id))"),
                {"class_id": _AUDIT_CHAIN_LOCK_CLASS, "tenant_id": tenant_id},
            )
        newest, tail = self._read_tail(db, tenant_id)
        if newest is not None:
            newest_at = newest.created_at
            if newest_at.tzinfo is None:
                newest_at = newest_at.replace(tzinfo=timezone.utc)
            newest_at = newest_at.astimezone(timezone.utc)
            if created_at <= newest_at:
                created_at = newest_at + timedelta(microseconds=1)
        prev_hash = tail.entry_hash if tail is not None else "GENESIS"
        entry_hash = compute_audit_entry_hash(
            prev_hash=prev_hash,
            entry_id=entry_id,
            tenant_id=tenant_id,
            actor_role=payload["actor_role"],
            action=payload["action"],
            resource_type=payload["resource_type"],
            resource_id=payload["resource_id"],
            metadata=metadata,
            created_at=created_at,
        )
        db.add(
            AuditLogModel(
                id=entry_id,
                tenant_id=tenant_id,
                actor_role=payload["actor_role"],
                action=payload["action"],
                resource_type=payload["resource_type"],
                resource_id=payload["resource_id"],
                metadata_json=metadata,
                prev_hash=prev_hash,
                entry_hash=entry_hash,
                created_at=created_at,
            )
        )
        db.flush()

    def __iter__(self) -> Iterator[dict[str, Any]]:
        return iter(self._read({}))

    def values_where(self, **filters: str) -> list[dict[str, Any]]:
        if not filters:
            raise ValueError("audit_filters_required")
        return self._read(filters)

    def _read(self, filters: dict[str, str]) -> list[dict[str, Any]]:
        return list(self.iter_where(**filters))

    def iter_where(self, **filters: str) -> Iterator[dict[str, Any]]:
        """The rows in values_where order, read in batches so a long chain never sits in memory."""
        with self._session_factory() as db:
            rows = db.execute(
                select(*_READ_COLUMNS)
                .where(*(getattr(AuditLogModel, key) == value for key, value in filters.items()))
                .order_by(AuditLogModel.created_at.asc(), AuditLogModel.id.asc())
                .execution_options(yield_per=_READ_BATCH)
            )
            for row in rows:
                yield {
                    "id": row.id,
                    "tenant_id": row.tenant_id,
                    "actor_role": row.actor_role,
                    "action": row.action,
                    "resource_type": row.resource_type,
                    "resource_id": row.resource_id,
                    "metadata": row.metadata_json,
                    "prev_hash": row.prev_hash,
                    "entry_hash": row.entry_hash,
                    "created_at": row.created_at.isoformat(),
                }

    def clear(self) -> None:
        with self._session_factory() as db:
            db.execute(delete(AuditLogModel))
            db.commit()
