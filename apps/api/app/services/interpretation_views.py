from __future__ import annotations

from uuid import UUID

from app.projections import (
    PROJECTION_VERSION,
    evidence_view,
    load_stream_slice,
    stream_position_for,
)
from app.schemas.contracts import InterpretationRequest, InterpretationView
from app.services.export_serialization import without_confidence_fields
from app.services.memory import sync_interpretation_view_memory
from app.repositories.runtime import scoring_repository, session_repository
from app.repositories.store import store
from app.services.retired_score_guard import refuse_retired_score
from app.services.retired_copies import copy_protocols, session_copy
from app.schemas.score_protocols import ScoringProtocolRetiredError


def create_interpretation_view(session_id: UUID, request: InterpretationRequest, *, tenant_id: str) -> InterpretationView:
    session = session_repository.get_session(session_id)
    if session is None or session.tenant_id != tenant_id:
        raise RuntimeError("session_not_found")
    score = scoring_repository.get_score(session_id)
    if score is None:
        raise RuntimeError("score_not_found")
    stream = load_stream_slice(session_id, tenant_id=tenant_id)
    view = evidence_view(
        stream,
        session=session,
        # The breakdown copies the raw score's free-form metrics: no model confidence at any depth (AGENTS.md).
        score_result=score.model_copy(update={"objective_metrics": without_confidence_fields(score.objective_metrics)}),
        request=request,
    )
    stream_position = stream_position_for(stream)
    store.interpretation_views[view.view_id] = {
        "session_id": str(view.session_id),
        "tenant_id": tenant_id,
        "payload": view.model_dump(mode="json"),
        "projection_version": PROJECTION_VERSION,
        "stream_position": stream_position,
        "created_at": view.created_at.isoformat(),
    }
    sync_interpretation_view_memory(view, tenant_id=tenant_id)
    return view


def get_interpretation_view(session_id: UUID, view_id: UUID) -> InterpretationView | None:
    payload = store.interpretation_views.get(view_id)
    if payload is None:
        return None
    view_payload = payload.get("payload")
    if not isinstance(view_payload, dict):
        return None
    view = InterpretationView.model_validate(view_payload)
    if view.session_id != session_id:
        return None
    # L539: the view holds the served score's dimension scores.
    refuse_retired_score(session_id, tenant_id=str(payload["tenant_id"]))
    protocol = copy_protocols(str(payload["tenant_id"]), [session_copy(session_id, payload.get("created_at"))])[0]
    if protocol is not None:
        raise ScoringProtocolRetiredError(protocol)
    return view
