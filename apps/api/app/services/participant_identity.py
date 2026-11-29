from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import Select, and_, or_, select

from app.db.router import get_session_for_tenant
from app.models.assessments import AssessmentParticipantModel, AssessmentRunModel
from app.schemas.sessions import Session
from app.repositories.store import store


ParticipantIdentitySource = Literal["assessment", "session"]
IDENTITY_UNAVAILABLE_LABEL = "Identity unavailable"


@dataclass(frozen=True)
class ParticipantIdentity:
    candidate_label: str
    candidate_email: str | None
    source: ParticipantIdentitySource
    run_id: UUID | None = None

    def as_projection_participant(self) -> dict[str, str | bool | None]:
        return {
            "participant_label": self.candidate_label,
            "participant_email": self.candidate_email,
            "identity_resolved": self.source != "session",
        }


def _uuid(value: object) -> UUID | None:
    if value in (None, ""):
        return None
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def _label(payload: dict) -> str | None:
    value = payload.get("participant_label")
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()


def _email(payload: dict) -> str | None:
    value = payload.get("participant_email")
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()


def _active_participant(payload: dict) -> bool:
    return not payload.get("is_preview") and not payload.get("revoked_at")


def _attempt_index(payload: dict) -> int:
    value = payload.get("attempt_index")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            pass
    return 1 if not payload.get("source_session_id") else 2**31 - 1


def _assessment_identities(tenant_id: str, session_ids: set[UUID] | Select | None = None) -> dict[UUID, ParticipantIdentity]:
    conditions = [AssessmentParticipantModel.run_id.in_(
        select(AssessmentRunModel.id).where(AssessmentRunModel.organization_id == tenant_id),
    )]
    if session_ids is not None:
        ids = session_ids if isinstance(session_ids, Select) else [str(sid) for sid in session_ids]
        participant = AssessmentParticipantModel
        group = select(participant.attempt_group_id).where(
            participant.organization_id == tenant_id, participant.session_id.in_(ids),
        )
        if not isinstance(session_ids, Select):
            # Resolve the small group list first; OR with a subquery scans the whole run.
            with get_session_for_tenant(tenant_id) as db:
                group = db.scalars(group).all()
        # Keep revoked source attempts: active descendants still inherit their identity.
        conditions.append(or_(
            participant.session_id.in_(ids),
            and_(participant.attempt_group_id != "", participant.attempt_group_id.in_(group)),
        ))
    grouped: dict[str, list[dict]] = defaultdict(list)
    for payload in store.assessment_participants.values_where(*conditions, organization_id=tenant_id):
        if payload.get("is_preview"):
            continue
        participant_id = str(payload["id"])
        group_id = str(payload.get("attempt_group_id") or f"participant:{participant_id}")
        grouped[group_id].append(payload)

    identities: dict[UUID, ParticipantIdentity] = {}
    for payloads in grouped.values():
        active_payloads = [payload for payload in payloads if _active_participant(payload)]
        if not active_payloads:
            continue
        payload_by_session_id = {
            str(payload["session_id"]): payload
            for payload in payloads
            if payload.get("session_id")
        }
        identity_roots: list[dict] = []
        for payload in active_payloads:
            root = payload
            visited_session_ids: set[str] = set()
            while root.get("source_session_id"):
                source_session_id = str(root["source_session_id"])
                if source_session_id in visited_session_ids:
                    break
                visited_session_ids.add(source_session_id)
                source = payload_by_session_id.get(source_session_id)
                if source is None:
                    break
                root = source
            identity_roots.append(root)
        original = min(
            identity_roots,
            key=lambda payload: (
                _attempt_index(payload),
                str(payload.get("created_at") or ""),
                str(payload.get("id") or ""),
            ),
        )
        label = _label(original)
        if label is None:
            continue
        identity = ParticipantIdentity(
            candidate_label=label,
            candidate_email=_email(original),
            source="assessment",
            run_id=_uuid(original.get("run_id")),
        )
        for payload in active_payloads:
            session_id = _uuid(payload.get("session_id"))
            if session_id is not None:
                identities[session_id] = identity
    return identities


def participant_identities_by_session(
    tenant_id: str,
    session_ids: set[UUID] | Select | None = None,
) -> dict[UUID, ParticipantIdentity]:
    return _assessment_identities(tenant_id, session_ids)


def participant_identity_for_session(
    session: Session,
    identities_by_session: dict[UUID, ParticipantIdentity] | None = None,
) -> ParticipantIdentity:
    identities = (
        identities_by_session
        if identities_by_session is not None
        else _assessment_identities(session.tenant_id, {session.id})
    )
    return identities.get(
        session.id,
        ParticipantIdentity(
            candidate_label=IDENTITY_UNAVAILABLE_LABEL,
            candidate_email=None,
            source="session",
        ),
    )
