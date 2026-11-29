from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import require_roles
from app.core.security import UserContext
from app.schemas.memory import MemoryEntryListResponse, MemoryEntryRead, SessionMemoryDigest
from app.schemas.score_protocols import SCORING_PROTOCOL_RETIRED, ScoringProtocolRetiredError
from app.repositories.runtime import session_repository
from app.repositories.store import store
from app.services.retired_copies import copy_protocols, digest_copy, entry_copy

router = APIRouter(prefix="/v1/memory", tags=["memory"])


@router.get("/entries", response_model=MemoryEntryListResponse)
def list_memory_entries(
    layer: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "developer")),
) -> MemoryEntryListResponse:
    payloads: list[dict] = []
    for payload in store.memory_entries.values_where(tenant_id=user.tenant_id):
        if payload.get("tenant_id") != user.tenant_id:
            continue
        if layer is not None and payload.get("layer") != layer:
            continue
        if status_filter is not None and payload.get("status") != status_filter:
            continue
        payloads.append(payload)
    # L539: an entry over a retired score lists with null text and metadata.
    protocols = copy_protocols(user.tenant_id, [
        entry_copy(payload["source_entity_type"], payload["source_entity_id"], payload["metadata_json"], payload["updated_at"])
        for payload in payloads
    ])
    return MemoryEntryListResponse(items=[
        MemoryEntryRead.model_validate(
            {**payload, "text_content": None, "metadata_json": None, "score_status": SCORING_PROTOCOL_RETIRED}
            if protocol else payload
        )
        for payload, protocol in zip(payloads, protocols, strict=True)
    ])


@router.get("/session-digests/{session_id}", response_model=SessionMemoryDigest)
def get_session_memory_digest(
    session_id: UUID,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "developer")),
) -> SessionMemoryDigest:
    session = session_repository.get_session(session_id)
    if session is None or session.tenant_id != user.tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    payload = store.session_memory_digests.get(session_id)
    if payload is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session memory digest not found")
    # L539: a digest that holds a retired score's trigger codes answers 409.
    protocol = copy_protocols(user.tenant_id, [digest_copy(session_id, payload["facts_json"], payload["updated_at"])])[0]
    if protocol is not None:
        raise ScoringProtocolRetiredError(protocol)
    return SessionMemoryDigest.model_validate(payload)
