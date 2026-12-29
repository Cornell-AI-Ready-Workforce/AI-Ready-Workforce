"""WS19 P-2/P-3 — server-authoritative attempt finalization.

The attempt clock normally anchors at the ``session_started`` event. A fresh
cowork Attempt 1 instead anchors at the first server-observed tour termination,
capped at three minutes after ``session_started``. The immutable anchor then
counts only active time for the session policy's ``time_limit_minutes`` (populated from the task
family's governance ``duration_minutes`` at assessment launch). At the deadline,
every mutation refuses with ``candidate_session_time_expired``. A worker sweep
or candidate read finalizes the last committed state as the attempt submission via
``freeze_expired_session_if_due`` — partial work is observable incompleteness,
never a non-completion. Run close finalizes started in-flight sessions the same
way via ``finalize_session_for_run_close`` (D87 abandonment disposition).

Concurrency: the status write CASes on a still-mutable status under the row
lock (one winner between freeze and candidate submit). The status, the
lifecycle events, the score job and the participant mirror commit in one
transaction (``session_finalization.finalize_submission``), and the events
carry deterministic producer ids plus unique-type enforcement, so a retried
freeze never duplicates them. A session that an older build left submitted
without its event or score job is healed on a later read by
``_reconcile_interrupted_freeze`` (quiet-period guarded); a missing score job
additionally heals on the next candidate debrief read
(``_maybe_enqueue_score_heal``). Accepted pilot risk: a request admitted just
before the deadline (e.g. a long assistant turn) may append trailing
assistant-side telemetry after it — deliverable content cannot change that
way: the assistant effect transaction checks the deadline under the session
lock before writing any revision. The frozen submission is unaffected.

Scope: finalization snapshots deliverables for cowork workspace sessions —
the only launched assessment instrument shape (the SwiftSeal/Tessellate
pilot family included). Families requiring oral defense or a primary
deliverable have no timeout-aware finalization path and would fail their
scoring preconditions; do not administer them with a timebox.
"""

from __future__ import annotations

import logging
from typing import Any, Literal
from uuid import UUID

from app.events.content import content_reference
from app.schemas.score_protocols import is_retired_protocol
from app.schemas.sessions import Session
from app.repositories.runtime import session_repository
from app.repositories.session_reads import SessionAccess, frozen_snapshot_protocol

from app.repositories import session_clock
from app.repositories.session_clock import (
    _session_policy,
    _session_started_event,
    session_deadline,
)
logger = logging.getLogger(__name__)
TimeboxState = Literal["running", "paused", "expired"]
# System marker, never candidate prose: scored when an attempt ends with no
# committed deliverable so the score job reaches a terminal result instead of
# failing ``scoring_response_required``.
EMPTY_ATTEMPT_FINAL_RESPONSE = "[Attempt ended before any deliverable was committed.]"
_FROZEN_STATUSES = frozenset({"submitted", "scored", "void"})
_MUTABLE_STATUSES = frozenset({"active", "ready", "in_progress"})


def should_defer_timebox_until_tour(session: Any) -> bool:
    """Mark only fresh cowork Attempt 1 starts for the bounded tour window."""
    from app.services.cowork_session import is_cowork_workspace_session

    policy = _session_policy(session)
    time_limit = policy.get("time_limit_minutes")
    return (
        type(time_limit) is int
        and time_limit > 0
        and is_cowork_workspace_session(policy)
        and policy.get("attempt_role") != "final_memo"
    )


def session_timebox_state(
    session: Any, *, events: list[dict[str, Any]] | None = None
) -> TimeboxState:
    return session_clock.timebox_fields(session, events=events)["timebox_state"]


def freeze_expired_session_if_due(
    session_id: str | UUID,
    *,
    tenant_id: str,
    submit_source: Literal["timebox", "autorevoke"] = "timebox",
    session: SessionAccess | None = None,
    journey_expired: bool = False,
) -> Session | None:
    """Idempotent finalization on candidate reads and tenant worker sweeps.

    Returns the frozen session when a freeze happened, else None.
    """
    # An expired, still-open session pays one extra timebox read here (light
    # read, timebox, full read, timebox); scored, void and unexpired sessions,
    # the common case, skip the full load.
    if session is not None:
        if session.status in {"scored", "void"}:
            return None
        if (session.status != "submitted" and submit_source == "timebox" and not journey_expired
                and not session_clock.session_time_expired(session)):
            return None
    session = session_repository.get_session(UUID(str(session_id)))
    if session is None or session.tenant_id != tenant_id:
        return None
    if session.status in _FROZEN_STATUSES:
        _reconcile_interrupted_freeze(session, tenant_id=tenant_id)
        return None
    state = session_timebox_state(session)
    if journey_expired:
        submit_source = "autorevoke"
    if state == "expired":
        source = "time_expired_freeze"
    elif journey_expired and session_clock.timebox_started(session):
        source = "autorevoke"
    else:
        return None
    if _unfinalizable(session):
        return None
    return _finalize_session(session, tenant_id=tenant_id, source=source, submit_source=submit_source)


def _unfinalizable(session: Session) -> bool:
    """Item 41 (D1): no freeze, heal or score job for a retired or malformed snapshot; log the session id.

    Callers check it only where a write would follow, so a session that needs no write logs nothing.

    A malformed snapshot (no flow_config mapping) fails the score job insert, so the freeze would raise.
    """
    protocol = frozen_snapshot_protocol(session.instrument_snapshot)
    if protocol is None:
        logger.info("session_finalization_skipped_malformed_snapshot session_id=%s", session.id)
        return True
    if is_retired_protocol(protocol):
        logger.info("session_finalization_skipped_retired_protocol session_id=%s", session.id)
        return True
    return False


# A freeze that crashed between the status write and the event append leaves a
# submitted session with no ``session_submitted`` event. The next read heals
# it — but only once the session has been quiet for this long, so a normal
# candidate submit mid-write (status saved, events milliseconds away) is never
# mistaken for a crashed freeze.
_RECONCILE_QUIET_SECONDS = 60
# The progress poll validator (api/workspace_progress_poll.py) copies the
# conditions below to decide when a 304 may skip this reconcile; change them together.


def _reconcile_interrupted_freeze(
    session: Session,
    *,
    tenant_id: str,
    source: str = "time_expired_freeze",
    require_expired: bool = True,
) -> str:
    """Returns "clean" (nothing to do), "deferred" (a crashed freeze may
    exist but the quiet period has not elapsed), or "reconciled"."""
    if session.status != "submitted":
        return "clean"
    if session.submit_source == "autorevoke" and session_timebox_state(session) != "expired":
        source = "autorevoke"
        require_expired = False
    if require_expired and session_timebox_state(session) != "expired":
        return "clean"
    updated_at = session.updated_at
    if updated_at is None or (session_clock._now() - updated_at).total_seconds() < _RECONCILE_QUIET_SECONDS:
        # Cannot yet distinguish a crashed freeze from a normal submit
        # mid-write; only a missing lifecycle event marks it suspect.
        if not any(
            event.get("event_type") == "session_submitted"
            for event in session_repository.list_events(str(session.id))
        ):
            return "deferred"
        return "clean"
    if any(
        event.get("event_type") == "session_submitted"
        for event in session_repository.list_events(str(session.id))
    ):
        # Events landed; a crash later can only have skipped the side
        # effects. A missing submit-owned score job is the signal — the
        # replayed effects are idempotent (analytics is not re-emitted, so a
        # crashed emit stays lost rather than risking a duplicate). The
        # participant projection and session digest additionally self-heal
        # on the debrief read and the next ingest/read refresh.
        from app.services.assessment_preflight import is_assessment_session
        from app.services.score_submission import get_submit_owned_live_score_job

        if not is_assessment_session(session):
            return "clean"
        if (
            get_submit_owned_live_score_job(
                tenant_id, session_id=str(session.id)
            )
            is not None
        ) or _unfinalizable(session):
            return "clean"
        from app.services.session_finalization import finalize_submission

        finalize_submission(session, events=[], submit=None)
        _run_freeze_side_effects(session, tenant_id=tenant_id, emit=False)
        return "reconciled"

    if _unfinalizable(session):
        return "clean"
    from app.services.cowork_brief import (
        render_cowork_submission,
        select_cowork_submission_snapshot,
    )
    from app.services.cowork_session import is_cowork_workspace_session

    selected = None
    submission_text = (
        "" if session.final_response == EMPTY_ATTEMPT_FINAL_RESPONSE
        else (session.final_response or "")
    )
    final_response = session.final_response or EMPTY_ATTEMPT_FINAL_RESPONSE
    if is_cowork_workspace_session(session.policy):
        selected = select_cowork_submission_snapshot(
            session.instrument_snapshot,
            session_id=str(session.id),
            tenant_id=tenant_id,
        )
        submission_text = render_cowork_submission(selected) if selected else ""
        final_response = submission_text or EMPTY_ATTEMPT_FINAL_RESPONSE
    _append_freeze_events_and_side_effects(
        session,
        tenant_id=tenant_id,
        source=source,
        submission_text=submission_text,
        final_response=final_response,
        selected=selected,
    )
    return "reconciled"


def finalize_session_for_run_close(
    session_id: str | UUID,
    *,
    tenant_id: str,
) -> Session | None:
    """WS19 P-3 (D87): run close submits every started in-flight session.

    Never-started sessions are left untouched — the closed run refuses
    launches, so they are inert, and freezing them would mint empty
    submissions and garbage score jobs. Retries once on a concurrent
    revision/status conflict; a surviving conflict means a concurrent
    candidate submit finalized the session instead.
    """
    for _attempt in range(2):
        session = session_repository.get_session(UUID(str(session_id)))
        if session is None or session.tenant_id != tenant_id:
            return None
        if session.status in _FROZEN_STATUSES:
            outcome = _reconcile_interrupted_freeze(
                session,
                tenant_id=tenant_id,
                source="run_closed_freeze",
                require_expired=False,
            )
            if outcome == "deferred":
                raise RuntimeError("run_close_finalization_deferred")
            return None
        if _session_started_event(str(session.id)) is None or _unfinalizable(session):
            return None
        frozen = _finalize_session(
            session, tenant_id=tenant_id, source="run_closed_freeze"
        )
        if frozen is not None:
            return frozen
    # Retries exhausted: only success if a concurrent writer finalized —
    # a still-mutable started session on a closed run must surface, never
    # read as swept.
    session = session_repository.get_session(UUID(str(session_id)))
    if session is not None and session.status not in _FROZEN_STATUSES:
        raise RuntimeError("run_close_finalization_unresolved")
    return None


def _finalize_session(
    session: Session,
    *,
    tenant_id: str,
    source: str,
    submit_source: Literal["timebox", "autorevoke"] | None = None,
) -> Session | None:
    """Submit the last committed state; one winner against candidate submit.

    Reuses the candidate-submit machinery with the freeze selection: every
    linked, eligible cowork deliverable is included as it stands, including
    untouched seeds. An attempt with no linked, eligible files submits the
    ``EMPTY_ATTEMPT_FINAL_RESPONSE`` marker so scoring still reaches a
    terminal result. Returns None when a concurrent
    writer won the status/revision CAS.
    """
    # Local imports: this module sits below the endpoints but beside the wide
    # service modules, and these pull large dependency trees.
    from app.services.cowork_brief import (
        cowork_selection_stream_position,
        render_cowork_submission,
        select_cowork_submission_snapshot,
    )
    from app.services.cowork_session import is_cowork_workspace_session

    selected = None
    if is_cowork_workspace_session(session.policy):
        selection_events = session_repository.list_events(str(session.id))
        selection_position = cowork_selection_stream_position(selection_events)
        selected = select_cowork_submission_snapshot(
            session.instrument_snapshot,
            session_id=str(session.id),
            tenant_id=tenant_id,
            events=selection_events,
        )
    submission_text = render_cowork_submission(selected) if selected else ""
    final_response = submission_text or EMPTY_ATTEMPT_FINAL_RESPONSE

    payload = session.model_dump(mode="json")
    payload["instrument_snapshot"] = session.instrument_snapshot
    payload["status"] = "submitted"
    payload["submit_source"] = submit_source or ("run_close" if source == "run_closed_freeze" else "timebox")
    payload["final_response"] = final_response
    # Stamped with the status CAS: the reconciler's quiet period measures
    # from the finalization write, not the candidate's last edit.
    payload["updated_at"] = session_clock._now().isoformat()
    frozen = Session.model_validate(payload)

    from app.services.session_finalization import finalize_submission

    def still_due(db, events: list[dict]) -> bool:
        if source == "autorevoke":
            from app.services.assessment_runs_access import session_journey_expired

            # A reset can move the journey limit before we get the session lock.
            return session_clock.timebox_started(session, events=events) and session_journey_expired(
                db, session.id, tenant_id=tenant_id,
            )
        return session_timebox_state(session, events=events) == "expired"

    finalized = finalize_submission(frozen, events=_freeze_events(
        frozen, source=source, submission_text=submission_text, final_response=final_response, selected=selected,
    ), guard=None if source == "run_closed_freeze" else still_due, submit={
        "from_statuses": _MUTABLE_STATUSES,
        "values": {key: getattr(frozen, key) for key in ("submit_source", "final_response", "updated_at")},
        "expected_artifact_revisions": None if selected is None else {
            deliverable.artifact_id: deliverable.revision_id for deliverable in selected},
        "expected_selection_position": None if selected is None else selection_position,
    })
    # A refused transition means a concurrent writer finalized; the caller's
    # retry or the next lazy read converges.
    if not finalized.transition.applied:
        return None
    _run_freeze_side_effects(frozen, tenant_id=tenant_id, emit=finalized.inserted > 0)
    return frozen


def _append_freeze_events_and_side_effects(
    frozen: Session,
    *,
    tenant_id: str,
    source: str,
    submission_text: str,
    final_response: str,
    selected: Any,
) -> None:
    """The healer: an older build left this session submitted without its events."""
    from app.services.session_finalization import finalize_submission

    finalized = finalize_submission(frozen, events=_freeze_events(
        frozen, source=source, submission_text=submission_text, final_response=final_response, selected=selected,
    ), submit=None)
    # Two concurrent finalizers can both reach here; the event-stream lock
    # dedups the second batch. Only the writer that actually inserted emits
    # the (non-idempotent) analytics event.
    _run_freeze_side_effects(frozen, tenant_id=tenant_id, emit=finalized.inserted > 0)


def _freeze_events(
    session: Session, *, source: str, submission_text: str, final_response: str, selected: Any,
) -> list[dict[str, Any]]:
    deadline = session_deadline(session)
    events: list[dict[str, Any]] = []
    if source == "time_expired_freeze":
        events.append(
            {
                "event_type": "session_time_expired",
                "producer_event_id": f"session-time-expired:{session.id}",
                "payload": {
                    "deadline": deadline.isoformat() if deadline else None,
                    "time_limit_minutes": _session_policy(session).get(
                        "time_limit_minutes"
                    ),
                },
            }
        )
    events.append(
        {
            "event_type": "session_submitted",
            "producer_event_id": f"session-submitted:{session.id}",
            "payload": {
                "source": source,
                "has_submission_text": bool(submission_text.strip()),
                "submission_length": len(submission_text),
                "empty_submission": not submission_text.strip(),
                "raw_content_retained": bool(
                    _session_policy(session).get("raw_content_opt_in")
                ),
                "primary_deliverable_id": None,
                **(
                    {
                        "workspace_deliverables": [
                            {
                                "deliverable_key": deliverable.key,
                                "artifact_id": deliverable.artifact_id,
                                "revision_id": deliverable.revision_id,
                                "content_hash": deliverable.content_hash,
                            }
                            for deliverable in selected
                        ]
                    }
                    if selected is not None
                    else {}
                ),
            },
        }
    )
    events.append(
        {
            "event_type": "final_response_captured",
            "producer_event_id": f"final-response-captured:{session.id}",
            "payload": {
                **content_reference(
                    store="sessions",
                    key=str(session.id),
                    field="final_response",
                    body=final_response,
                ),
                **(
                    {"system_generated": True}
                    if not submission_text.strip()
                    else {}
                ),
            },
        }
    )
    return events


def _run_freeze_side_effects(frozen: Session, *, tenant_id: str, emit: bool) -> None:
    """Effects after the finalization commit; all idempotent except the analytics emit."""
    from app.services.analytics_events import emit_session_submitted
    from app.services.memory import session_digest_service

    from app.services.session_segments import enqueue_session_segments

    enqueue_session_segments(UUID(str(frozen.id)), tenant_id=tenant_id)
    session_digest_service.refresh(
        str(frozen.id), tenant_id=tenant_id, force=True
    )
    if emit:
        emit_session_submitted(frozen)
