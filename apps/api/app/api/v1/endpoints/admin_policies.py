from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import require_roles
from app.core.security import UserContext
from app.schemas.retention import (
    AdminPolicy,
    AdminPolicyUpdateRequest,
    PurgeExpiredRequest,
    PurgeExpiredResponse,
)
from app.services.admin_policy import get_policy, save_policy
from app.repositories.audit import audit
from app.services.raw_content_purge import RawContentPurgeIncomplete, run_raw_content_purge

router = APIRouter(prefix="/v1/admin/policies", tags=["admin-policies"])


@router.get("", response_model=AdminPolicy)
def get_admin_policy(
    user: UserContext = Depends(require_roles("admin")),
) -> AdminPolicy:
    return get_policy(user.tenant_id)


@router.patch("", response_model=AdminPolicy)
def patch_admin_policy(
    payload: AdminPolicyUpdateRequest,
    user: UserContext = Depends(require_roles("admin")),
) -> AdminPolicy:
    current = get_policy(user.tenant_id)

    merged = current.model_dump()
    merged.update(payload.model_dump(exclude_none=True))

    if merged["default_retention_ttl_days"] <= 0:
        raise HTTPException(status_code=400, detail="default_retention_ttl_days must be > 0")
    if merged["max_retention_ttl_days"] <= 0:
        raise HTTPException(status_code=400, detail="max_retention_ttl_days must be > 0")
    if merged["default_retention_ttl_days"] > merged["max_retention_ttl_days"]:
        raise HTTPException(status_code=400, detail="default_retention_ttl_days cannot exceed max_retention_ttl_days")

    updated = AdminPolicy.model_validate(merged)
    saved = save_policy(updated)
    audit(user, "update", "admin_policy", user.tenant_id, payload.model_dump(exclude_none=True))
    return saved


@router.post("/purge-expired", response_model=PurgeExpiredResponse)
def purge_expired_raw_content(
    payload: PurgeExpiredRequest,
    user: UserContext = Depends(require_roles("admin")),
) -> PurgeExpiredResponse:
    try:
        purge_run_id, proof = run_raw_content_purge(user, dry_run=payload.dry_run)
    except RawContentPurgeIncomplete as exc:
        code = "raw_content_purge_incomplete"
        raise HTTPException(status_code=500, detail={
            "detail": code, "error_code": code, "purge_run_id": exc.purge_run_id,
            "failed_session_ids": exc.failed_session_ids, "audit_recorded": exc.audit_recorded,
        }) from None
    return PurgeExpiredResponse(
        purge_run_id=purge_run_id,
        purged_sessions=len(proof),
        purged_session_ids=[item.session_id for item in proof],
        proof=proof,
        dry_run=payload.dry_run,
    )
