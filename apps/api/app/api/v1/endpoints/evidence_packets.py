from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status

from app.api.deps import require_roles
from app.core.security import UserContext
from app.schemas.contracts import EvidencePacket, EvidencePacketCreateRequest
from app.schemas.jobs import JobAccepted
from app.repositories.audit import audit
from app.services.evidence_packets import get_evidence_packet
from app.services.jobs import submit_job
from app.repositories.runtime import session_repository

router = APIRouter(prefix="/v1/evidence-packets", tags=["evidence-packets"])


@router.post("", response_model=JobAccepted, status_code=status.HTTP_202_ACCEPTED)
def create_evidence_packet_job(
    payload: EvidencePacketCreateRequest,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JobAccepted:
    if idempotency_key is None or not idempotency_key.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing Idempotency-Key header")
    session = session_repository.get_session(payload.session_id)
    if session is None or session.tenant_id != user.tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    accepted = submit_job(
        job_type="evidence_packet",
        target_type="session",
        target_id=payload.session_id,
        user=user,
        request_payload={"session_id": str(payload.session_id)},
        idempotency_key=idempotency_key,
    )
    audit(user, "submit_job", "evidence_packet", str(payload.session_id), {"job_id": str(accepted.job_id)})
    return accepted


@router.get("/{packet_id}", response_model=EvidencePacket)
def evidence_packet(
    packet_id: UUID,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> EvidencePacket:
    packet = get_evidence_packet(packet_id, user.tenant_id)
    if packet is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence packet not found")
    audit(user, "read", "evidence_packet", str(packet_id))
    return packet
