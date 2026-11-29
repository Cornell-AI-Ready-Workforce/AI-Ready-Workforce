from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from typing import Any
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.core.platform_operator_audit_hash import (
    compute_platform_operator_audit_hash,
)
from app.core.request_context import get_request_id
from app.db.session import SessionLocal
from app.models.events import PlatformOperatorAuditLogModel


_APPEND_MAX_ATTEMPTS = 8
_append_lock = Lock()


@dataclass(frozen=True)
class PlatformOperatorAuditVerificationResult:
    valid: bool
    checked_entries: int
    error_code: str | None = None
    error_detail: str | None = None
    failed_index: int | None = None


def _current_chain_tip(db: Session) -> PlatformOperatorAuditLogModel | None:
    child = aliased(PlatformOperatorAuditLogModel)
    tips = (
        db.execute(
            select(PlatformOperatorAuditLogModel)
            .where(
                ~select(child.id)
                .where(
                    child.prev_hash
                    == PlatformOperatorAuditLogModel.entry_hash
                )
                .exists()
            )
            .limit(2)
        )
        .scalars()
        .all()
    )
    if len(tips) == 1:
        return tips[0]
    if len(tips) > 1:
        raise RuntimeError("platform_operator_audit_multiple_chain_tips")
    if db.execute(
        select(PlatformOperatorAuditLogModel.id).limit(1)
    ).first() is not None:
        raise RuntimeError("platform_operator_audit_chain_tip_missing")
    return None


def append_platform_operator_audit(
    *,
    actor_subject: str,
    action: str,
    outcome: str,
    target_tenant_id: str | None = None,
    request_id: str | None = None,
    deduplicate: bool = False,
    api_key_id: str | None = None,
) -> None:
    """Append one event to the global operator chain.

    This intentionally uses the shared session: the ledger is GLOBAL_SHARED
    and contains no tenant-owned operational rows.
    """
    for _attempt in range(_APPEND_MAX_ATTEMPTS):
        with _append_lock, SessionLocal() as db:
            try:
                append_operator_audit_in_session(
                    db, actor_subject=actor_subject, action=action, outcome=outcome,
                    target_tenant_id=target_tenant_id, request_id=request_id,
                    deduplicate=deduplicate, api_key_id=api_key_id,
                )
                db.commit()
            except IntegrityError:
                db.rollback()
                continue
            return
    raise RuntimeError("platform_operator_audit_append_conflict_exhausted")


def append_operator_audit_in_session(
    db: Session, *, actor_subject: str, action: str, outcome: str,
    target_tenant_id: str | None = None, request_id: str | None = None,
    deduplicate: bool = False, api_key_id: str | None = None,
) -> None:
    """Join the caller's transaction without changing historical hash inputs."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(230930, 1)"))
    resolved_request_id = request_id or get_request_id() or str(uuid4())
    if deduplicate and db.scalar(select(PlatformOperatorAuditLogModel.id).where(
        PlatformOperatorAuditLogModel.request_id == resolved_request_id,
        PlatformOperatorAuditLogModel.actor_subject == actor_subject,
        PlatformOperatorAuditLogModel.action == action,
        PlatformOperatorAuditLogModel.outcome == outcome,
        PlatformOperatorAuditLogModel.target_tenant_id == target_tenant_id,
    ).limit(1)) is not None:
        return
    entry_id = str(uuid4())
    created_at = datetime.now(timezone.utc)
    previous = _current_chain_tip(db)
    prev_hash = previous.entry_hash if previous is not None else "GENESIS"
    entry_hash = compute_platform_operator_audit_hash(
        prev_hash=prev_hash, entry_id=entry_id, actor_subject=actor_subject,
        action=action, outcome=outcome, target_tenant_id=target_tenant_id,
        request_id=resolved_request_id, created_at=created_at, api_key_id=api_key_id,
    )
    db.add(PlatformOperatorAuditLogModel(
        id=entry_id, actor_subject=actor_subject, action=action, outcome=outcome,
        target_tenant_id=target_tenant_id, request_id=resolved_request_id,
        created_at=created_at, prev_hash=prev_hash, entry_hash=entry_hash,
        api_key_id=api_key_id,
    ))
    db.flush()


def list_platform_operator_audit_entries() -> list[dict[str, Any]]:
    """Read the GLOBAL_SHARED ledger for offline verification."""
    with SessionLocal() as db:
        rows = (
            db.execute(
                select(PlatformOperatorAuditLogModel).order_by(
                    PlatformOperatorAuditLogModel.created_at.asc(),
                    PlatformOperatorAuditLogModel.id.asc(),
                )
            )
            .scalars()
            .all()
        )
        return [
            {
                "id": row.id,
                "actor_subject": row.actor_subject,
                "actor_type": "operator",
                "action": row.action,
                "outcome": row.outcome,
                "target_tenant_id": row.target_tenant_id,
                "request_id": row.request_id,
                "created_at": row.created_at,
                "prev_hash": row.prev_hash,
                "entry_hash": row.entry_hash,
                "api_key_id": row.api_key_id,
            }
            for row in rows
        ]


def verify_platform_operator_audit_chain(
    entries: list[dict[str, Any]],
) -> PlatformOperatorAuditVerificationResult:
    if not entries:
        return PlatformOperatorAuditVerificationResult(
            valid=True,
            checked_entries=0,
        )

    by_prev_hash: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for index, row in enumerate(entries):
        by_prev_hash.setdefault(str(row.get("prev_hash") or ""), []).append(
            (index, row)
        )

    expected_prev_hash = "GENESIS"
    checked_entries = 0
    for _ in entries:
        candidates = by_prev_hash.get(expected_prev_hash, [])
        if len(candidates) != 1:
            return PlatformOperatorAuditVerificationResult(
                valid=False,
                checked_entries=checked_entries,
                error_code="operator_audit_chain_invalid",
                error_detail="prev_hash_mismatch",
                failed_index=candidates[0][0] if candidates else None,
            )

        index, row = candidates[0]
        created_at_raw = row.get("created_at")
        if isinstance(created_at_raw, str):
            created_at = datetime.fromisoformat(created_at_raw)
        elif isinstance(created_at_raw, datetime):
            created_at = created_at_raw
        else:
            return PlatformOperatorAuditVerificationResult(
                valid=False,
                checked_entries=checked_entries,
                error_code="operator_audit_chain_invalid",
                error_detail="missing_created_at",
                failed_index=index,
            )

        recomputed = compute_platform_operator_audit_hash(
            prev_hash=expected_prev_hash,
            entry_id=str(row.get("id")),
            actor_subject=str(row.get("actor_subject")),
            action=str(row.get("action")),
            outcome=str(row.get("outcome")),
            target_tenant_id=(
                str(row["target_tenant_id"])
                if row.get("target_tenant_id") is not None
                else None
            ),
            request_id=str(row.get("request_id")),
            created_at=created_at,
            api_key_id=(
                str(row["api_key_id"])
                if row.get("api_key_id") is not None
                else None
            ),
        )
        if str(row.get("entry_hash") or "") != recomputed:
            return PlatformOperatorAuditVerificationResult(
                valid=False,
                checked_entries=checked_entries,
                error_code="operator_audit_chain_invalid",
                error_detail="entry_hash_mismatch",
                failed_index=index,
            )

        expected_prev_hash = recomputed
        checked_entries += 1

    return PlatformOperatorAuditVerificationResult(
        valid=True,
        checked_entries=checked_entries,
    )
