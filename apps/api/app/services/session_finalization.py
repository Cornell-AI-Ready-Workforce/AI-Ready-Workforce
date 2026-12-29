"""One transaction finalizes a submission (item 32, B-S2, A-S2).

Manual submit, the deadline freeze, run close and the worker sweep call finalize_submission. Under
the session row lock and in one tenant transaction it writes the status change, the defense child
session and its event, the submission events, the score job intent and the participant mirror.
Nothing of it commits alone. Lock order: the session row, then the job and participant rows.
Under the lock it refuses a session frozen on a retired protocol (item 41) before it writes more.
Effects outside the database (analytics, segments, digest, audit) run after the commit.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from app.repositories.timebox_events import list_timebox_events

from fastapi import HTTPException, status as http_status

from app.core.candidate_session import CANDIDATE_SESSION_MUTATION_CLOSED_DETAIL
from app.db.router import get_session_for_current_tenant
from app.events import build_stream_events
from app.repositories.runtime import session_repository
from app.repositories.session_insert import insert_session
from app.repositories.session_reads import frozen_snapshot_protocol, lock_session, refuse_retired_frozen_protocol
from app.repositories.session_writes import SessionTransition
from app.repositories.store import store
from app.schemas.jobs import JobAccepted
from app.schemas.sessions import Session
from app.services.assessment_preflight import is_assessment_session
from app.services.assessment_runs_records import mirror_submission
from app.services.candidate_session_access import require_candidate_session_accessible
from app.services.score_submission import add_live_score_job, announce_live_score_job, get_submit_owned_live_score_job

# A retry or a concurrent finalizer that reaches the append adds none of these a second time.
SUBMISSION_UNIQUE_EVENT_TYPES = frozenset({"session_time_expired", "session_submitted", "final_response_captured"})


def require_submit_access(session: Session) -> None:
    """Item 41 (D1): the participant's access error first, then the frozen protocol, before any freeze or write.

    A freeze inside the access check skips a retired or malformed session (session_timebox._unfinalizable).
    A malformed snapshot is not retired: submit keeps its own error for it.
    """
    require_candidate_session_accessible(session)
    refuse_retired_frozen_protocol(frozen_snapshot_protocol(session.instrument_snapshot))


@dataclass
class Finalized:
    transition: SessionTransition
    score_job: JobAccepted | None = None
    inserted: int = 0


class _ClockChanged(Exception):
    """Abort the entire status transaction before creating any submission effects."""


def finalize_submission(
    session: Session,
    *,
    events: Sequence[dict[str, Any]],
    submit: Mapping[str, Any] | None,
    defense_session: Session | None = None,
    guard: Callable[[Any, list[dict]], bool] | None = None,
) -> Finalized:
    """Finalize the built submitted session in one transaction.

    submit holds the status transition arguments (session_repository.submit). None repairs a row that
    is already submitted: an older build left it without an event, a score job or the mirror.
    """
    outcome = Finalized(SessionTransition(applied=False, status=None))
    added: list[int] = []

    def write(db, locked=None) -> None:
        refuse_retired_frozen_protocol((locked or lock_session(db, session.tenant_id, session.id)).scoring_protocol)
        if guard is not None and not guard(db, list_timebox_events(session.id, db=db)):
            raise _ClockChanged
        lifecycle = list(events)
        if defense_session is not None:
            insert_session(db, store.sessions, defense_session)
            lifecycle.insert(0, {"event_type": "defense_session_created",
                                 "payload": {"defense_session_id": str(defense_session.id)}})
        outcome.inserted = store.session_events.append_batch_in(
            db, session.id, build_stream_events(lifecycle, producer="session_lifecycle"),
            unique_event_types=SUBMISSION_UNIQUE_EVENT_TYPES,
        )
        if is_assessment_session(session):
            outcome.score_job, max_attempts = add_live_score_job(db, session, created_by=session.candidate_id)
            if max_attempts is not None:
                added.append(max_attempts)
            db.flush()
        mirror_submission(db, session.id, tenant_id=session.tenant_id,
                          score_job_id=None if outcome.score_job is None else outcome.score_job.job_id)

    if submit is None:
        with get_session_for_current_tenant() as db:
            locked = lock_session(db, session.tenant_id, session.id)
            status = None if locked is None else locked.status
            if status == "submitted":
                write(db, locked)
                db.commit()
        outcome.transition = SessionTransition(applied=status == "submitted", status=status)
    else:
        try:
            outcome.transition = session_repository.submit(session.id, tenant_id=session.tenant_id, effects=write, **submit)
        except _ClockChanged:
            return outcome
    if added and outcome.score_job is not None:
        announce_live_score_job(session.tenant_id, str(session.id), outcome.score_job, added[0])
    return outcome


def repair_repeat_submit(session: Session, score_job: JobAccepted | None) -> JobAccepted:
    """A repeat submit on a submitted row repairs an older half-submit: a missing score job or mirror. No event.

    The status can change between the read and the lock. A row that turned scored returns its submit-owned job
    and inserts nothing; a row that turned void answers what a fresh request answers.
    """
    repaired = finalize_submission(session, events=[], submit=None)
    if repaired.transition.status == "void":
        require_candidate_session_accessible(session_repository.get_session(session.id))
        raise HTTPException(status_code=http_status.HTTP_409_CONFLICT, detail=CANDIDATE_SESSION_MUTATION_CLOSED_DETAIL)
    job = repaired.score_job or score_job
    if job is None and repaired.transition.status == "scored":
        job = get_submit_owned_live_score_job(session.tenant_id, session_id=str(session.id))
        if job is None:
            raise HTTPException(status_code=http_status.HTTP_409_CONFLICT, detail="assessment_score_job_missing")
    if job is None:
        raise HTTPException(status_code=http_status.HTTP_409_CONFLICT, detail=CANDIDATE_SESSION_MUTATION_CLOSED_DETAIL)
    return job
