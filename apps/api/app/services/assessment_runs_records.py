from __future__ import annotations

import hmac
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select

from app.db.router import (
    get_session_for_current_tenant,
)
from app.models.assessments import (
    AssessmentParticipantModel,
    AssessmentRunModel,
)
from app.models.events import AuditLogModel, EventLogModel
from app.models.organizations import (
    OrganizationModel,
)

from app.repositories.runtime import session_repository
from app.repositories.session_clock import session_started_in
from app.repositories.session_reads import get_candidate_assessment, lock_session
from app.schemas.sessions import Session
from app.repositories.session_writes import resume_reset_employee, transition_session_status
from app.repositories.store import store
from app.core.candidate_session import CANDIDATE_MUTABLE_SESSION_STATUSES
from app.core.assessment_runs_common import (
    ASSESSMENT_AUTOREVOKE_ACTOR_ID,
    _datetime_payload_value,
    _now,
    _parse_datetime,
)


def _participant_payloads(run_id: UUID, tenant_id: str) -> list[dict[str, Any]]:
    return [
        payload
        for payload in store.assessment_participants.values_where(organization_id=tenant_id, run_id=str(run_id))
        if payload["organization_id"] == tenant_id and payload["run_id"] == str(run_id)
    ]


def _run_payloads(tenant_id: str) -> list[dict[str, Any]]:
    return [payload for payload in store.assessment_runs.values_where(organization_id=tenant_id) if payload["organization_id"] == tenant_id]


def _get_run_payload(run_id: UUID, *, tenant_id: str) -> dict[str, Any]:
    payload = store.assessment_runs.get(run_id)
    if payload is None or payload["organization_id"] != tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="assessment run not found")
    return payload


def _participant_payload_from_row(row: AssessmentParticipantModel) -> dict[str, Any]:
    return {
        "id": row.id,
        "organization_id": row.organization_id,
        "run_id": row.run_id,
        "task_family_id": row.task_family_id,
        "is_preview": row.is_preview,
        "session_id": row.session_id,
        "participant_label": row.participant_label,
        "participant_email": row.participant_email,
        "launch_token_hash": row.launch_token_hash,
        "launch_metadata": row.launch_metadata or {},
        "attempt_group_id": row.attempt_group_id,
        "attempt_index": row.attempt_index,
        "attempt_role": row.attempt_role,
        "source_session_id": row.source_session_id,
        "source_pack_variant": row.source_pack_variant,
        "feedback_condition": row.feedback_condition,
        "launch_expires_at": _datetime_payload_value(row.launch_expires_at),
        "score_job_id": row.score_job_id,
        "launched_at": _datetime_payload_value(row.launched_at),
        "submitted_at": _datetime_payload_value(row.submitted_at),
        "scored_at": _datetime_payload_value(row.scored_at),
        "revoked_at": _datetime_payload_value(row.revoked_at),
        "revoked_by_user_id": row.revoked_by_user_id,
        "revoke_reason": row.revoke_reason,
        "debrief_viewed_at": _datetime_payload_value(row.debrief_viewed_at),
        "created_at": _datetime_payload_value(row.created_at),
        "updated_at": _datetime_payload_value(row.updated_at),
    }


_PARTICIPANT_EXPECTATION_UNSET = object()
_PARTICIPANT_DATETIME_FIELDS = frozenset(
    {
        "launch_expires_at",
        "launched_at",
        "submitted_at",
        "scored_at",
        "revoked_at",
        "debrief_viewed_at",
        "updated_at",
    }
)


class _AssessmentRunClosedDuringMutationError(RuntimeError):
    pass


class _OrganizationInactiveDuringMutationError(RuntimeError):
    def __init__(self, status_value: str):
        super().__init__(status_value)
        self.status_value = status_value


def _run_payload_from_row(row: AssessmentRunModel) -> dict[str, Any]:
    return {
        "id": row.id,
        "organization_id": row.organization_id,
        "task_family_id": row.task_family_id,
        "attempt_keys": row.attempt_keys or [],
        "policy": row.policy or {},
        "title": row.title,
        "status": row.status,
        "panel_study": row.panel_study,
        "created_by": row.created_by,
        "created_at": _datetime_payload_value(row.created_at),
        "updated_at": _datetime_payload_value(row.updated_at),
    }


def _lock_run_row(
    db: Any,
    *,
    run_id: UUID,
    tenant_id: str,
) -> AssessmentRunModel:
    row = db.execute(
        select(AssessmentRunModel)
        .where(AssessmentRunModel.id == str(run_id))
        .where(AssessmentRunModel.organization_id == tenant_id)
        .with_for_update()
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="assessment run not found",
        )
    return row


def _lock_active_run_row(
    db: Any,
    *,
    run_id: UUID,
    tenant_id: str,
) -> AssessmentRunModel:
    row = _lock_run_row(db, run_id=run_id, tenant_id=tenant_id)
    if row.status == "closed":
        raise _AssessmentRunClosedDuringMutationError
    return row


def _participant_model_from_payload(
    payload: dict[str, Any],
) -> AssessmentParticipantModel:
    return AssessmentParticipantModel(
        id=str(payload["id"]),
        organization_id=str(payload["organization_id"]),
        run_id=(
            str(payload["run_id"])
            if payload.get("run_id") is not None
            else None
        ),
        task_family_id=str(payload["task_family_id"]),
        is_preview=bool(payload.get("is_preview")),
        session_id=payload.get("session_id"),
        participant_label=str(payload["participant_label"]),
        participant_email=str(payload["participant_email"]),
        launch_token_hash=str(payload["launch_token_hash"]),
        launch_metadata=dict(payload.get("launch_metadata") or {}),
        attempt_group_id=payload.get("attempt_group_id"),
        attempt_index=payload.get("attempt_index"),
        attempt_role=str(payload["attempt_role"]),
        source_session_id=payload.get("source_session_id"),
        source_pack_variant=payload.get("source_pack_variant"),
        feedback_condition=payload.get("feedback_condition"),
        launch_expires_at=_parse_datetime(payload.get("launch_expires_at")),
        score_job_id=payload.get("score_job_id"),
        launched_at=_parse_datetime(payload.get("launched_at")),
        submitted_at=_parse_datetime(payload.get("submitted_at")),
        scored_at=_parse_datetime(payload.get("scored_at")),
        revoked_at=_parse_datetime(payload.get("revoked_at")),
        revoked_by_user_id=payload.get("revoked_by_user_id"),
        revoke_reason=payload.get("revoke_reason"),
        debrief_viewed_at=_parse_datetime(payload.get("debrief_viewed_at")),
        created_at=_parse_datetime(payload.get("created_at")) or _now(),
        updated_at=_parse_datetime(payload.get("updated_at")) or _now(),
    )


def _insert_participant_for_active_run(
    payload: dict[str, Any],
    *,
    run_id: UUID,
    tenant_id: str,
) -> None:
    with get_session_for_current_tenant() as db:
        _lock_active_run_row(db, run_id=run_id, tenant_id=tenant_id)
        db.add(_participant_model_from_payload(payload))
        db.commit()


def _insert_preview_participant(payload: dict[str, Any]) -> None:
    with get_session_for_current_tenant() as db:
        db.add(_participant_model_from_payload(payload))
        db.commit()


def _update_active_participant(
    participant_id: UUID,
    *,
    tenant_id: str,
    updates: dict[str, Any],
    expected_token_hash: str | None = None,
    expected_session_id: object = _PARTICIPANT_EXPECTATION_UNSET,
    expected_updated_at: str | None = None,
    reentry: bool = False,
    mark_expired: bool = False,
    active_run_id: UUID | None = None,
    participant_to_add: dict[str, Any] | None = None,
    require_active_organization: bool = False,
) -> tuple[dict[str, Any] | None, bool]:
    """Lock, reload, and partially update a non-revoked participant row."""
    with get_session_for_current_tenant() as db:
        if require_active_organization:
            # Share-lock the organization row first (the operator PATCH locks it
            # FOR UPDATE; upload and assignment also lock it before the run), so a
            # suspension commits either before this claim or after it.
            org_status = db.scalar(
                select(OrganizationModel.status)
                .where(OrganizationModel.id == tenant_id)
                .with_for_update(read=True)
            )
            if org_status != "active":
                raise _OrganizationInactiveDuringMutationError(str(org_status))
        if active_run_id is not None:
            _lock_active_run_row(
                db,
                run_id=active_run_id,
                tenant_id=tenant_id,
            )
        row = db.execute(
            select(AssessmentParticipantModel)
            .where(AssessmentParticipantModel.id == str(participant_id))
            .where(AssessmentParticipantModel.organization_id == tenant_id)
            .with_for_update()
        ).scalar_one_or_none()
        if row is None:
            return None, False
        if row.revoked_at is not None:
            return _participant_payload_from_row(row), False
        if (
            expected_token_hash is not None
            and not hmac.compare_digest(row.launch_token_hash, expected_token_hash)
        ):
            return _participant_payload_from_row(row), False
        if (
            expected_session_id is not _PARTICIPANT_EXPECTATION_UNSET
            and row.session_id
            != (
                str(expected_session_id)
                if expected_session_id is not None
                else None
            )
        ):
            return _participant_payload_from_row(row), False
        if (
            expected_updated_at is not None
            and _parse_datetime(row.updated_at)
            != _parse_datetime(expected_updated_at)
        ):
            return _participant_payload_from_row(row), False
        if (reentry or mark_expired) and row.session_id and row.launch_metadata.get("employee_link"):
            if session_started_in(db, row.session_id):
                return _participant_payload_from_row(row), reentry
        if mark_expired:
            now = _now()
            expires = _parse_datetime(row.launch_expires_at)
            if expires is None or expires > now:
                return _participant_payload_from_row(row), False
            row.launch_metadata = {**row.launch_metadata, "expired_at": now.isoformat()}
            row.updated_at = now
        if reentry:
            resume_reset_employee(row, updates["updated_at"])
            row.launch_metadata = {**row.launch_metadata, "replay_attempted_at": updates["updated_at"].isoformat()}
        for field, value in updates.items():
            if field in _PARTICIPANT_DATETIME_FIELDS and isinstance(value, str):
                value = _parse_datetime(value)
            setattr(row, field, value)
        if participant_to_add is not None:
            db.add(_participant_model_from_payload(participant_to_add))
        if updates.get("session_id") and row.source_session_id:
            from app.services.feedback_chat import close_chat
            close_chat(UUID(row.source_session_id), db=db, tenant_id=tenant_id)
        db.flush()
        payload = _participant_payload_from_row(row)
        db.commit()
        return payload, True


def _candidate_assessment(
    session_id: UUID, *, tenant_id: str, candidate_id: str,
) -> tuple[dict[str, Any], Session]:
    pair = get_candidate_assessment(session_id, tenant_id=tenant_id, candidate_id=candidate_id)
    if pair is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="assessment session not found")
    participant, session = pair
    return _participant_payload_from_row(participant), session


def _find_participant_by_session(session_id: UUID, *, tenant_id: str) -> dict[str, Any]:
    for payload in store.assessment_participants.values_where(session_id=str(session_id), organization_id=tenant_id):
        return payload
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="assessment session not found")


def _optional_participant_by_session(session_id: UUID, *, tenant_id: str) -> dict[str, Any] | None:
    try:
        return _find_participant_by_session(session_id, tenant_id=tenant_id)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            return None
        raise


def _update_participant_session_fields(
    session_id: UUID,
    *,
    tenant_id: str,
    updates: dict[str, Any],
) -> None:
    participant_payload = _optional_participant_by_session(session_id, tenant_id=tenant_id)
    if participant_payload is None:
        return
    now = _now()
    _update_active_participant(
        UUID(participant_payload["id"]),
        tenant_id=tenant_id,
        expected_session_id=session_id,
        updates={
            **updates,
            "updated_at": now,
        },
    )


def mirror_submission(db, session_id: UUID, *, tenant_id: str, score_job_id: UUID | None) -> None:
    """The participant's submitted_at and score_job_id, in the finalization transaction (A-S2).

    The caller holds the session row lock; this locks the participant row after it. A revoked
    participant keeps its row, and an existing submitted_at stays.
    """
    row = db.execute(
        select(AssessmentParticipantModel)
        .where(AssessmentParticipantModel.session_id == str(session_id))
        .where(AssessmentParticipantModel.organization_id == tenant_id)
        .with_for_update()
    ).scalars().first()
    if row is None or row.revoked_at is not None:
        return
    now = _now()
    updates: dict[str, Any] = {"submitted_at": row.submitted_at or now}
    if score_job_id is not None:
        updates["score_job_id"] = str(score_job_id)
    if any(getattr(row, field) != value for field, value in updates.items()):
        for field, value in {**updates, "updated_at": now}.items():
            setattr(row, field, value)


def lock_participant_session_first(db, participant_id: Any, *, tenant_id: str, run_id: Any) -> Any:
    """Lock the participant's session row, then the participant row, on db; return the row or None.

    This is the finalization lock order (item 32). A revoke that then writes the session on db never
    holds the participant row while it waits for the session row. A launch that sets session_id
    between the read and the lock makes it retry.
    """
    where = (AssessmentParticipantModel.id == str(participant_id),
             AssessmentParticipantModel.organization_id == tenant_id,
             AssessmentParticipantModel.run_id == str(run_id))
    for _attempt in range(3):
        session_id = db.scalar(select(AssessmentParticipantModel.session_id).where(*where))
        if session_id:
            lock_session(db, tenant_id, session_id)
        row = db.execute(select(AssessmentParticipantModel).where(*where).with_for_update()).scalar_one_or_none()
        if row is None or row.session_id == session_id:
            return row
        db.rollback()
    raise RuntimeError("participant_session_changed_during_lock")


def revoke_audit_exists(participant):
    """The sweep and the locked repair must both ignore audits from before a reset."""
    return select(AuditLogModel.id).where(
        AuditLogModel.tenant_id == participant.organization_id,
        AuditLogModel.action == "revoke",
        AuditLogModel.resource_type == "assessment_participant",
        AuditLogModel.resource_id == participant.id,
        AuditLogModel.created_at >= participant.revoked_at,
    ).exists()


def ensure_autorevoke_audit(db, row: AssessmentParticipantModel, *, new_closure: bool = False) -> bool:
    """Record a locked automatic closure before a reset or staff revoke can replace it."""
    if not new_closure and db.scalar(select(revoke_audit_exists(row))):
        return False
    store.audit_logs.append_in_session(db, {
        "tenant_id": row.organization_id, "actor_role": "system", "action": "revoke",
        "created_at": row.revoked_at if new_closure else _now(),
        "resource_type": "assessment_participant", "resource_id": row.id,
        "metadata": {"run_id": row.run_id, "session_id": row.session_id,
                     "reason": row.revoke_reason, "revoked_by_user_id": row.revoked_by_user_id},
    })
    return True


def _void_revoked_session(db, participant_payload: dict[str, Any], *, tenant_id: str) -> bool:
    """Void the session of a revoked participant and add session_voided, on db under the session row lock."""
    session_id_value = participant_payload.get("session_id")
    if not session_id_value:
        return False

    session_id = UUID(str(session_id_value))
    session = session_repository.get_session(session_id)
    if session is None or session.tenant_id != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="assessment participant session is unavailable",
        )

    changed = False
    revoked_at = (
        _parse_datetime(participant_payload.get("revoked_at"))
        or _now()
    )
    # The locked status: a stale read must not skip the void.
    current = lock_session(db, tenant_id, session_id).status
    if current != "void":
        if (participant_payload.get("revoked_by_user_id") == ASSESSMENT_AUTOREVOKE_ACTOR_ID
                and current not in CANDIDATE_MUTABLE_SESSION_STATUSES):
            raise ValueError("session_status_changed_during_submit")
        transition_session_status(db, session_id=str(session_id), tenant_id=tenant_id, from_statuses={current},
                                  to_status="void", values={"updated_at": revoked_at})
        changed = True

    void_event = db.scalar(select(EventLogModel.id).where(
        EventLogModel.tenant_id == tenant_id, EventLogModel.session_id == str(session_id),
        EventLogModel.event_type == "session_voided", EventLogModel.created_at >= revoked_at,
    ).limit(1))
    if void_event is None:
        from app.events import build_stream_events

        store.session_events.append_batch_in(
            db,
            session_id,
            build_stream_events([
                {
                    "event_type": "session_voided",
                    "occurred_at": revoked_at,
                    "payload": {
                        "reason": participant_payload.get("revoke_reason"),
                        "participant_id": str(participant_payload["id"]),
                        "revoked_by_user_id": participant_payload.get(
                            "revoked_by_user_id"
                        ),
                    },
                }
            ], producer="session_lifecycle"),
        )
        changed = True
    return changed


def _tenant_participant(participant_id: Any, *, tenant_id: str) -> dict[str, Any] | None:
    if not participant_id:
        return None
    try:
        participant = store.assessment_participants.get(UUID(str(participant_id)))
    except ValueError:
        return None
    if participant is None or participant["organization_id"] != tenant_id:
        return None
    return participant
