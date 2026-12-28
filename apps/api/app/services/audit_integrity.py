from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.core.audit_hash import compute_audit_entry_hash
from app.repositories.store import store


@dataclass(frozen=True)
class AuditVerificationResult:
    valid: bool
    checked_entries: int
    error_code: str | None = None
    error_detail: str | None = None
    failed_index: int | None = None


def _intact_length(entries: Iterable[dict[str, Any]]) -> int | None:
    """The length of an intact chain, or None. It holds only the rows that arrive before their predecessor."""
    waiting: dict[str, dict[str, Any]] = {}
    expected_prev_hash = "GENESIS"
    length = 0
    for entry in entries:
        if entry["prev_hash"] in waiting:
            return None
        waiting[entry["prev_hash"]] = entry
        while (row := waiting.pop(expected_prev_hash, None)) is not None:
            if row["entry_hash"] != compute_audit_entry_hash(
                prev_hash=expected_prev_hash,
                entry_id=row["id"],
                tenant_id=row["tenant_id"],
                actor_role=row["actor_role"],
                action=row["action"],
                resource_type=row["resource_type"],
                resource_id=row["resource_id"],
                metadata=row["metadata"] or {},
                created_at=datetime.fromisoformat(row["created_at"]),
            ):
                return None
            expected_prev_hash = row["entry_hash"]
            length += 1
    return None if waiting else length


def verify_tenant_audit_logs(tenant_id: str) -> AuditVerificationResult:
    length = _intact_length(store.audit_logs.iter_where(tenant_id=tenant_id))
    if length is not None:
        return AuditVerificationResult(valid=True, checked_entries=length)
    # Only a broken chain needs every row at once, to name the failed entry.
    return verify_audit_chain(store.audit_logs.values_where(tenant_id=tenant_id))


def verify_audit_chain(entries: list[dict[str, Any]]) -> AuditVerificationResult:
    if not entries:
        return AuditVerificationResult(valid=True, checked_entries=0)

    by_prev_hash: dict[str, list[int]] = {}
    for idx, row in enumerate(entries):
        by_prev_hash.setdefault(str(row.get("prev_hash") or ""), []).append(idx)

    expected_prev_hash = "GENESIS"
    checked_entries = 0
    for _ in entries:
        candidates = by_prev_hash.pop(expected_prev_hash, [])
        if not candidates:
            remaining = [idx for group in by_prev_hash.values() for idx in group]
            entry_hashes = {row.get("entry_hash") for row in entries}
            broken = next(
                (idx for idx in remaining if entries[idx].get("prev_hash") not in entry_hashes),
                None,
            )
            return AuditVerificationResult(
                valid=False,
                checked_entries=checked_entries + 1,
                error_code="audit_chain_invalid",
                error_detail="prev_hash_mismatch" if broken is not None else "unreachable_from_genesis",
                failed_index=broken if broken is not None else remaining[0],
            )
        if len(candidates) > 1:
            return AuditVerificationResult(
                valid=False,
                checked_entries=checked_entries + 1,
                error_code="audit_chain_invalid",
                error_detail="duplicate_prev_hash",
                failed_index=candidates[0],
            )

        idx = candidates[0]
        row = entries[idx]
        row_entry_hash = str(row.get("entry_hash") or "")

        created_at_raw = row.get("created_at")
        if isinstance(created_at_raw, str):
            created_at = datetime.fromisoformat(created_at_raw)
        elif isinstance(created_at_raw, datetime):
            created_at = created_at_raw
        else:
            return AuditVerificationResult(
                valid=False,
                checked_entries=checked_entries + 1,
                error_code="audit_chain_invalid",
                error_detail="missing_created_at",
                failed_index=idx,
            )

        recomputed = compute_audit_entry_hash(
            prev_hash=expected_prev_hash,
            entry_id=str(row.get("id")),
            tenant_id=str(row.get("tenant_id")),
            actor_role=str(row.get("actor_role")),
            action=str(row.get("action")),
            resource_type=str(row.get("resource_type")),
            resource_id=str(row.get("resource_id")),
            metadata=row.get("metadata", {}) or {},
            created_at=created_at,
        )

        if row_entry_hash != recomputed:
            return AuditVerificationResult(
                valid=False,
                checked_entries=checked_entries + 1,
                error_code="audit_chain_invalid",
                error_detail="entry_hash_mismatch",
                failed_index=idx,
            )
        expected_prev_hash = row_entry_hash
        checked_entries += 1

    return AuditVerificationResult(valid=True, checked_entries=checked_entries)
