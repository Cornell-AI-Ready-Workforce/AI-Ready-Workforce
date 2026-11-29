from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, status

from app.api.deps import require_roles
from app.core.security import UserContext
from app.schemas.operator import ReleaseGateSnapshot, ReleaseGateSnapshotUpsertRequest
from app.services.release_gates import (
    get_release_gate_snapshot,
    upsert_release_gate_snapshot,
)


router = APIRouter(prefix="/v1/release-gates", tags=["release-gates"])

GateIdPath = Annotated[str, Path(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")]
AdminUser = Annotated[UserContext, Depends(require_roles("admin"))]


@router.get("/{gate_id}/snapshot", response_model=ReleaseGateSnapshot)
def read_release_gate_snapshot(
    gate_id: GateIdPath,
    user: AdminUser,
) -> ReleaseGateSnapshot:
    snapshot = get_release_gate_snapshot(tenant_id=user.tenant_id, gate_id=gate_id)
    if snapshot is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Release gate snapshot not found",
        )
    return snapshot


@router.put("/{gate_id}/snapshot", response_model=ReleaseGateSnapshot)
def write_release_gate_snapshot(
    gate_id: GateIdPath,
    payload: ReleaseGateSnapshotUpsertRequest,
    user: AdminUser,
) -> ReleaseGateSnapshot:
    return upsert_release_gate_snapshot(
        tenant_id=user.tenant_id,
        gate_id=gate_id,
        payload=payload,
        updated_by_user_id=user.user_id,
    )
