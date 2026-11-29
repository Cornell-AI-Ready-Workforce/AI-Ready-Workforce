"""Frozen score inputs and adaptive flexibility context assembly."""

from __future__ import annotations

from uuid import UUID

from app.schemas.sessions import Session
from app.services.cowork_session import is_cowork_workspace_session
from app.services.deliverable_utils import (
    get_deliverable,
    list_session_deliverables,
    render_deliverable_submission_text,
)
from app.repositories.runtime import session_repository
from app.services.scoring import (
    _candidate_response_sections_from_text,
)


def _adaptive_source_session(session: Session) -> Session:
    policy = session.policy if isinstance(session.policy, dict) else {}
    raw_source_session_id = policy.get("source_session_id")
    if raw_source_session_id is None:
        raise RuntimeError("adaptive_source_session_missing")
    try:
        source_session_id = UUID(str(raw_source_session_id))
    except ValueError as exc:
        raise RuntimeError("adaptive_source_session_invalid") from exc
    source_session = session_repository.get_session(source_session_id)
    if source_session is None or source_session.tenant_id != session.tenant_id:
        raise RuntimeError("adaptive_source_session_unavailable")
    return source_session


def _session_deliverable_sections(session: Session) -> list[str]:
    if is_cowork_workspace_session(session.policy):
        return []
    policy = session.policy if isinstance(session.policy, dict) else {}
    primary_deliverable_id = policy.get("primary_deliverable_id")
    if isinstance(primary_deliverable_id, str) and primary_deliverable_id.strip():
        rendered = render_deliverable_submission_text(
            get_deliverable(UUID(primary_deliverable_id))
        )
        if rendered:
            return [rendered]
    return [
        part
        for part in (
            render_deliverable_submission_text(item)
            for item in list_session_deliverables(session.id)
        )
        if part.strip()
    ]


def _session_deliverable_text(session: Session) -> str:
    return "\n\n".join(_session_deliverable_sections(session))


def _candidate_response_sections(
    session: Session,
    *,
    deliverable_text: str,
    oral_bundle: str | None,
) -> list[str]:
    if is_cowork_workspace_session(session.policy):
        final_response = str(session.final_response or "").strip()
        sections = _candidate_response_sections_from_text(final_response)
    else:
        deliverable_sections = _session_deliverable_sections(session)
        final_response = str(session.final_response or "").strip()
        sections = []
        if final_response and final_response != deliverable_text.strip():
            sections.append(final_response)
        sections.extend(deliverable_sections)
    if oral_bundle and oral_bundle.strip():
        sections.append(oral_bundle.strip())
    return sections
