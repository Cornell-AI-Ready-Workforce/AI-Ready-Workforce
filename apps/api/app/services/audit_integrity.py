from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.core.audit_hash import compute_audit_entry_hash


@dataclass(frozen=True)
class AuditVerificationResult:
    valid: bool
    checked_entries: int
    error_code: str | None = None
    error_detail: str | None = None
    failed_index: int | None = None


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
