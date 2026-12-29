from __future__ import annotations

import hmac
from contextlib import nullcontext
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select, text

from app.db.router import (
    get_session_for_current_tenant,
)
from app.models.assessments import (
    AssessmentParticipantModel,
)

from app.schemas.sessions import (
    Session,
)
from app.repositories.runtime import (
    session_repository,
)
from app.repositories.session_reads import skips_finalization
from app.core.assessment_runs_common import (
    ASSESSMENT_JOURNEY_TTL_HOURS,
    _now,
    _parse_datetime,
)
from app.services.assessment_runs_records import (
    _participant_payload_from_row,
)
from app.services.assessment_runs_tokens import (
    _hash_token,
)


def _raise_if_participant_revoked(payload: dict[str, Any] | None) -> None:
    if payload is not None and payload.get("revoked_at"):
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="assessment participant access was revoked",
        )


def session_journey_expired(db, session_id: UUID, *, tenant_id: str) -> bool:
    """Read the current journey in the finalizer's locked transaction."""
    row = db.scalar(select(AssessmentParticipantModel).where(
        AssessmentParticipantModel.organization_id == tenant_id,
        AssessmentParticipantModel.session_id == str(session_id),
    ))
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="assessment session not found")
    return assessment_journey_expired(_participant_payload_from_row(row), db=db)


def assessment_journey_expired(payload: dict[str, Any], *, now: datetime | None = None, db=None) -> bool:
    if payload.get("is_preview") or not payload.get("run_id"):
        return False
    first = payload
    if payload.get("source_session_id"):
        with nullcontext(db) if db is not None else get_session_for_current_tenant() as connection:
            row = connection.scalar(
                select(AssessmentParticipantModel)
                .where(AssessmentParticipantModel.organization_id == payload["organization_id"])
                .where(AssessmentParticipantModel.run_id == payload["run_id"])
                .where(AssessmentParticipantModel.session_id == payload["source_session_id"])
            )
            if row is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Task 2 source session is unavailable.",
                )
            first = _participant_payload_from_row(row)
    started = _parse_datetime(first.get("launched_at"))
    if first.get("session_id") and started is None:
        metadata = first.get("launch_metadata") or {}
        if metadata.get("employee_link") and metadata.get("employee_reset_pending"):
            expires = _parse_datetime(first.get("launch_expires_at"))
            if expires is not None:
                return (now or _now()) >= expires
        raise RuntimeError("assessment_journey_start_missing")
    return bool(
        first.get("session_id") and started is not None
        and (now or _now()) >= started + timedelta(hours=ASSESSMENT_JOURNEY_TTL_HOURS)
    )


def assessment_participant_expired(
    payload: dict[str, Any], *, now: datetime | None = None, include_void: bool = False,
) -> bool:
    if not assessment_journey_expired(payload, now=now):
        return False
    session_id = payload.get("session_id")
    if session_id:
        session = session_repository.get_session(UUID(str(session_id)))
        if session is not None and (
            session.status in {"submitted", "scored"}
            or (session.status == "void" and not include_void)
            # Item 41 (J1): a session the freeze skips stays active, so its journey does not expire either.
            or (session.status != "void" and skips_finalization(session.instrument_snapshot))
        ):
            return False
    return True


def freeze_before_autorevoke(payload: dict[str, Any]) -> None:
    from app.services.session_timebox import freeze_expired_session_if_due

    # Study entry also calls this before the journey limit when a candidate returns.
    if payload.get("session_id") and not payload.get("revoked_at"):
        freeze_expired_session_if_due(
            payload["session_id"], tenant_id=payload["organization_id"], submit_source="autorevoke",
            journey_expired=assessment_journey_expired(payload),
        )


def require_assessment_participant_accessible(payload: dict[str, Any]) -> Session | None:
    _raise_if_participant_revoked(payload)
    if not assessment_journey_expired(payload):
        return None
    frozen = None
    if payload.get("session_id"):
        from app.services.session_timebox import freeze_expired_session_if_due

        frozen = freeze_expired_session_if_due(
            payload["session_id"], tenant_id=payload["organization_id"], submit_source="autorevoke",
            journey_expired=True,
        )
    if assessment_participant_expired(payload, include_void=True):
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="assessment participant access was revoked",
        )

    return frozen


def _find_participant_by_token(token: str) -> dict[str, Any]:
    token_hash = _hash_token(token.strip())
    with get_session_for_current_tenant() as db:
        if db.bind is not None and db.bind.dialect.name == "postgresql":
            db.execute(
                text("SELECT set_config('app.assessment_launch_token_hash', :v, true)"),
                {"v": token_hash},
            )
        row = db.execute(
            select(AssessmentParticipantModel).where(
                AssessmentParticipantModel.launch_token_hash == token_hash
            )
        ).scalar_one_or_none()
        if row is not None and hmac.compare_digest(row.launch_token_hash, token_hash):
            return _participant_payload_from_row(row)
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="assessment link not found")


def _resolve_current_attempt_participant(
    participant_payload: dict[str, Any],
    *,
    tenant_id: str,
    candidate_id: str,
) -> dict[str, Any]:
    attempt_group_id = participant_payload.get("attempt_group_id")
    if not attempt_group_id:
        return participant_payload
    with get_session_for_current_tenant() as db:
        current = db.execute(
            select(AssessmentParticipantModel)
            .where(AssessmentParticipantModel.organization_id == tenant_id)
            .where(
                AssessmentParticipantModel.run_id
                == str(participant_payload["run_id"])
            )
            .where(
                AssessmentParticipantModel.attempt_group_id
                == str(attempt_group_id)
            )
            .order_by(
                AssessmentParticipantModel.attempt_index.desc().nulls_last(),
                AssessmentParticipantModel.created_at.desc(),
                AssessmentParticipantModel.id.desc(),
            )
            .limit(1)
        ).scalar_one_or_none()
        if current is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="assessment link not found",
            )
        current_payload = _participant_payload_from_row(current)
    current_candidate_id = str(
        (current_payload.get("launch_metadata") or {}).get("candidate_id") or ""
    )
    if not hmac.compare_digest(current_candidate_id, candidate_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="assessment attempt candidate identity is inconsistent",
        )
    return current_payload
