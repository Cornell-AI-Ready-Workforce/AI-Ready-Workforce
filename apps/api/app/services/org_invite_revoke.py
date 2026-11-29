from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy import select, update

from app.db.session import SessionLocal
from app.models.identity import OrgInviteModel
from app.repositories.store import store
from app.schemas.identity import PendingInvite
from app.services.org_directory import _invite_from_payload, _now, get_organization

def revoke_invite(*, organization_id: str, invite_id: str) -> tuple[PendingInvite, bool]:
    """Revoke with status-conditional UPDATEs, so a concurrent accept is never overwritten.

    The flag is True only when this call moved the invite from pending to revoked.
    A repeat revoke keeps its 200 response; an accepted invite is refused.
    """
    now = _now()
    in_org = (OrgInviteModel.id == invite_id, OrgInviteModel.organization_id == organization_id)
    revoke = update(OrgInviteModel).values(status="revoked", updated_at=now, revoked_at=now)
    with SessionLocal() as db:
        revoked_now = bool(db.execute(revoke.where(*in_org, OrgInviteModel.status == "pending")).rowcount)
        if not revoked_now and not db.execute(revoke.where(*in_org, OrgInviteModel.status == "revoked")).rowcount:
            if db.scalar(select(OrgInviteModel.id).where(*in_org)) is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invite not found")
            # COPY? Provisional organization-invite state error.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"detail": "Invite is not pending", "error_code": "invite_not_pending"},
            )
        db.commit()
    invite = _invite_from_payload(store.org_invites[invite_id], org_slug=get_organization(organization_id).slug)
    return invite, revoked_now
