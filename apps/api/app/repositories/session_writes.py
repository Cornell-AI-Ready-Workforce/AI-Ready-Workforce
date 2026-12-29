"""The one owner of a change of sessions.status on a stored row.

A transition is a conditional UPDATE: the expected current status is in its WHERE, so a writer that
read the row earlier cannot regress a status that a later commit set. The caller names the other
columns the transition writes; a writer that changes no status writes its own columns only.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select, update

from app.core.candidate_session import CANDIDATE_MUTABLE_SESSION_STATUSES
from app.models.assessments import AssessmentParticipantModel
from app.models.events import EventLogModel
from app.models.sessions import SessionModel
from app.models.workspace import CandidateWorkspaceArtifactModel

# A void is declared from any status: a revoke always wrote void, whatever status it read.
SESSION_STATUS_EDGES = frozenset({
    *((status, "submitted") for status in CANDIDATE_MUTABLE_SESSION_STATUSES),
    ("submitted", "scored"),
})
TRANSITION_COLUMNS = frozenset({"final_response", "submit_source", "updated_at"})


@dataclass(frozen=True)
class SessionTransition:
    applied: bool
    # The row's status after the call; None when no row matches the id and tenant.
    status: str | None
    revision_changed: bool = False


def transition_session_status(
    db,
    *,
    session_id: str,
    tenant_id: str,
    from_statuses: Iterable[str],
    to_status: str,
    values: Mapping[str, Any] | None = None,
) -> SessionTransition:
    """Move the row from one of from_statuses to to_status in the caller's transaction."""
    from_statuses = frozenset(from_statuses)
    undeclared = sorted(f"{source}->{to_status}" for source in from_statuses
                        if to_status != "void" and (source, to_status) not in SESSION_STATUS_EDGES)
    if not from_statuses or undeclared:
        raise ValueError(f"session_status_edge_undeclared:{','.join(undeclared)}")
    columns = dict(values or {})
    if not set(columns) <= TRANSITION_COLUMNS:
        raise ValueError(f"session_transition_column_invalid:{','.join(sorted(set(columns) - TRANSITION_COLUMNS))}")
    row = (SessionModel.id == session_id, SessionModel.tenant_id == tenant_id)
    result = db.execute(
        update(SessionModel).where(*row, SessionModel.status.in_(sorted(from_statuses)))
        .values(status=to_status, **columns).execution_options(synchronize_session=False)
    )
    if result.rowcount == 1:
        return SessionTransition(applied=True, status=to_status)
    return SessionTransition(applied=False, status=db.scalar(select(SessionModel.status).where(*row)))


def reopen_autorevoked_employee_session(db, tenant_id: str, session_id: str, now: datetime) -> bool:
    # Only employee reset, after locking the invitation and checking its clock.
    # Generic status transitions must still treat void as terminal.
    result = db.execute(
        update(SessionModel).where(
            SessionModel.tenant_id == tenant_id, SessionModel.id == session_id,
            SessionModel.status == "void", SessionModel.is_preview.is_(False), SessionModel.submit_source.is_(None),
        ).values(status="active", updated_at=now)
    )
    return result.rowcount == 1


def resume_reset_employee(row: AssessmentParticipantModel, at: datetime) -> None:
    """The first return through the link or an open tab owns the new journey clock."""
    if row.launch_metadata.get("employee_reset_pending"):
        metadata = dict(row.launch_metadata)
        del metadata["employee_reset_pending"]
        row.launch_metadata = metadata
        row.launched_at = row.updated_at = at


def resume_reset_employee_on_start(db, tenant_id: str, session_id: str, at: datetime) -> None:
    # The event append holds the session lock. A link click can still win the participant lock.
    row = db.scalar(select(AssessmentParticipantModel).where(
        AssessmentParticipantModel.organization_id == tenant_id,
        AssessmentParticipantModel.session_id == session_id,
        AssessmentParticipantModel.launched_at.is_(None),
    ).with_for_update())
    if row is not None:
        resume_reset_employee(row, at)


def submit_transition(
    db,
    *,
    session_id: str,
    tenant_id: str,
    from_statuses: Iterable[str],
    values: Mapping[str, Any],
    expected_artifact_revisions: dict[str, str] | None = None,
    expected_selection_position: int | None = None,
    read: Mapping[str, Any] | None = None,
    built: Mapping[str, Any] | None = None,
) -> SessionTransition:
    """Submit under the row lock; a workspace submission first checks the revisions it selected (WS19 P-2).

    With read and built (the payload the writer read and the one it built), the submit also writes a changed
    final_response, and merges the policy keys it changed into the locked policy, so a key another writer
    committed after the read stays.
    """
    policy_updates: dict[str, Any] = {}
    if read is not None and built is not None:
        if built["final_response"] != read["final_response"]:
            values = {**values, "final_response": built["final_response"]}
        policy_updates = {key: value for key, value in built["policy"].items() if read["policy"].get(key) != value}
    row = (SessionModel.id == session_id, SessionModel.tenant_id == tenant_id)
    current = db.execute(select(SessionModel.status, SessionModel.policy).where(*row).with_for_update()).one_or_none()
    status = None if current is None else current.status
    if expected_artifact_revisions is not None and status in from_statuses and _revisions_changed(
        db, session_id=session_id, tenant_id=tenant_id, expected_artifact_revisions=expected_artifact_revisions,
        expected_selection_position=expected_selection_position,
    ):
        return SessionTransition(applied=False, status=status, revision_changed=True)
    transition = transition_session_status(
        db, session_id=session_id, tenant_id=tenant_id, from_statuses=from_statuses, to_status="submitted",
        values=values,
    )
    if transition.applied and policy_updates:
        db.execute(update(SessionModel).where(*row).values(policy={**current.policy, **policy_updates}))
    return transition


def _revisions_changed(
    db, *, session_id: str, tenant_id: str, expected_artifact_revisions: dict[str, str],
    expected_selection_position: int | None,
) -> bool:
    later_selection = db.execute(
        select(EventLogModel.stream_position).where(
            EventLogModel.tenant_id == tenant_id,
            EventLogModel.session_id == session_id,
            EventLogModel.event_type == "workspace_deliverable_selection_changed",
            EventLogModel.stream_position > (expected_selection_position or 0),
        ).limit(1)
    ).scalar_one_or_none()
    if later_selection is not None:
        return True
    current_revisions = dict(db.execute(
        select(CandidateWorkspaceArtifactModel.artifact_id, CandidateWorkspaceArtifactModel.latest_revision_id).where(
            CandidateWorkspaceArtifactModel.tenant_id == tenant_id,
            CandidateWorkspaceArtifactModel.session_id == session_id,
            CandidateWorkspaceArtifactModel.artifact_id.in_(expected_artifact_revisions),
        )
    ).all())
    return current_revisions != expected_artifact_revisions


def set_policy_value(db, *, session_id: str, tenant_id: str, key: str, value: Any) -> bool:
    """Set one policy key under the row lock; the write carries no other column. False when no row matches."""
    row = db.execute(select(SessionModel).where(
        SessionModel.id == session_id, SessionModel.tenant_id == tenant_id,
    ).with_for_update()).scalar_one_or_none()
    if row is None:
        return False
    row.policy = {**row.policy, key: value}
    return True


def clear_final_response(db, *, session_id: str, tenant_id: str, at: datetime) -> None:
    """The raw-content purge: clear final_response and stamp updated_at; no other column."""
    db.execute(update(SessionModel).where(SessionModel.id == session_id, SessionModel.tenant_id == tenant_id)
               .values(final_response=None, updated_at=at))


def record_notice_delivered(db, *, session_id: str, tenant_id: str, at: datetime) -> None:
    """Stamp the first notice acknowledgement; a later one never resets it."""
    db.execute(update(SessionModel).where(
        SessionModel.id == session_id, SessionModel.tenant_id == tenant_id, SessionModel.notice_delivered_at.is_(None),
    ).values(notice_delivered_at=at, updated_at=at))
