"""Phase 2A.7 — audit-chain verification drill (importable form).

The CLI thin shim lives in ``apps/api/scripts/verify_tenant_audit_chain.py``;
this module holds the verification logic so it's testable without a
subprocess.
"""

from __future__ import annotations

from sqlalchemy import select

from app.core.audit_hash import compute_audit_entry_hash
from app.core.principal_context import PrincipalContext, with_principal
from app.db.router import get_session_for_tenant
from app.models.events import AuditLogModel


def verify_tenant_chain(tenant_id: str) -> tuple[bool, list[str]]:
    """Verify a tenant's audit hash chain.

    Returns ``(ok, findings)`` where ``ok`` is True iff every check
    passed, and ``findings`` lists every discrepancy.
    """
    findings: list[str] = []
    principal = PrincipalContext(
        tenant_id=tenant_id, user_id="audit_drill", actor_type="staff", roles=("admin",)
    )
    with with_principal(principal):
        with get_session_for_tenant(tenant_id) as db:
            rows = (
                db.execute(
                    select(AuditLogModel)
                    .where(AuditLogModel.tenant_id == tenant_id)
                    .order_by(AuditLogModel.created_at.asc(), AuditLogModel.id.asc())
                )
                .scalars()
                .all()
            )

    expected_prev = "GENESIS"
    for index, row in enumerate(rows):
        if row.tenant_id != tenant_id:
            findings.append(
                f"row {index} id={row.id}: foreign tenant_id={row.tenant_id!r} "
                f"in {tenant_id!r} stream"
            )
            continue
        if row.prev_hash != expected_prev:
            findings.append(
                f"row {index} id={row.id}: prev_hash {row.prev_hash!r} "
                f"!= expected {expected_prev!r}"
            )

        recomputed = compute_audit_entry_hash(
            prev_hash=row.prev_hash,
            entry_id=row.id,
            tenant_id=row.tenant_id,
            actor_role=row.actor_role,
            action=row.action,
            resource_type=row.resource_type,
            resource_id=row.resource_id,
            metadata=row.metadata_json or {},
            created_at=row.created_at,
        )
        if recomputed != row.entry_hash:
            findings.append(
                f"row {index} id={row.id}: entry_hash {row.entry_hash!r} "
                f"!= recomputed {recomputed!r}"
            )
        expected_prev = row.entry_hash

    return (not findings), findings
