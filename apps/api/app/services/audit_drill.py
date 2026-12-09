"""Phase 2A.7 — audit-chain verification drill (importable form).

The CLI thin shim lives in ``apps/api/scripts/verify_tenant_audit_chain.py``;
this module holds the verification logic so it's testable without a
subprocess.
"""

from __future__ import annotations

from sqlalchemy import select

from app.core.principal_context import PrincipalContext, with_principal
from app.db.router import get_session_for_tenant
from app.models.events import AuditLogModel
from app.services.audit_integrity import verify_audit_chain


def verify_tenant_chain(tenant_id: str) -> tuple[bool, list[str]]:
    """Verify a tenant's audit hash chain.

    Returns ``(ok, findings)`` with foreign rows or the first chain failure.
    """
    findings: list[str] = []
    principal = PrincipalContext(
        tenant_id=tenant_id, user_id="audit_drill", actor_type="staff", roles=("admin",)
    )
    with with_principal(principal):
        with get_session_for_tenant(tenant_id) as db:
            rows = (
                db.execute(select(AuditLogModel).where(AuditLogModel.tenant_id == tenant_id))
                .scalars()
                .all()
            )

    findings = [f"row id={row.id}: foreign tenant in audit stream" for row in rows if row.tenant_id != tenant_id]
    if findings:
        return False, findings

    result = verify_audit_chain([
        {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "actor_role": row.actor_role,
            "action": row.action,
            "resource_type": row.resource_type,
            "resource_id": row.resource_id,
            "metadata": row.metadata_json,
            "prev_hash": row.prev_hash,
            "entry_hash": row.entry_hash,
            "created_at": row.created_at,
        }
        for row in rows
    ])
    if result.failed_index is not None:
        row = rows[result.failed_index]
        findings.append(f"row id={row.id}: {result.error_detail}")
    return result.valid, findings
