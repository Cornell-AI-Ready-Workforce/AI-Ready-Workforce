from __future__ import annotations

import hmac
import json
from typing import Any
from uuid import UUID
from hashlib import sha256

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.candidate_session import CANDIDATE_MUTABLE_SESSION_STATUSES
from app.core.principal_context import PrincipalContext, with_principal
from app.db.router import (
    get_session_for_current_tenant,
)
from app.models.assessments import (
    AssessmentParticipantModel,
)

from app.schemas.assessments import (
    AssessmentParticipant,
    OpenEntryView,
)
from app.services.assessment_launch_tokens import (
    derive_open_entry_launch_token,
    derive_study_entry_launch_token,
    hash_assessment_launch_token,
)
from app.repositories.store import store
from app.services.assessment_runs import (
    _participant_from_payload,
    revoke_assessment_participant,
)
from app.services.assessment_launch_insert import require_launchable_family
from app.services.assessment_runs_access import (
    _find_participant_by_token,
    _resolve_current_attempt_participant,
    assessment_participant_expired,
)
from app.services.assessment_reentry import require_launch_accessible
from app.services.assessment_runs_protocol import _run_attempt_keys, _task_family_for_run
from app.services.assessment_preflight import (
    ASSESSMENT_PREFLIGHT_BOOTSTRAP_EVENTS,
    has_candidate_preflight_acknowledgement,
)
from app.repositories.runtime import session_repository
from app.repositories.session_clock import session_time_expired
from app.repositories.session_reads import skips_finalization
from app.core.assessment_runs_common import (
    ASSESSMENT_AUTOREVOKE_ACTOR_ID,
    ASSESSMENT_AUTOREVOKE_REASON,
    _now,
    _parse_datetime,
)
from app.services.assessment_runs_lifecycle import (
    create_assessment_participant,
)
from app.services.assessment_runs_records import (
    _get_run_payload,
    _participant_payload_from_row,
)
from app.services.assessment_runs_tokens import (
    _hash_token,
    _new_launch_token,
)
from app.services.source_pack_workspace import (
    SourcePackWorkspaceSeedError,
    WORKSPACE_DELIVERABLE_SELECTION_EVENT,
    frozen_instrument_workspace_seed_plan,
    has_complete_workspace_seed,
)


def enter_study_participant(
    *,
    connect_participant_id: str,
    connect_assignment_id: str,
    connect_project_id: str,
    org_slug: str | None = None,
) -> tuple[AssessmentParticipant, bool]:
    """Find or create the participant for a Connect study link.

    Without an organization slug, use the server's study-entry tenant and run.
    With a slug, use the matching organization's tenant and configured study-entry
    run after verifying that the run belongs to that tenant.
    The run and Connect participant ID determine the launch token so the same
    link can resume the participant. Return the participant and a creation flag.
    """
    settings = get_settings()
    tenant_id = settings.study_entry_tenant_id
    run_id_raw = settings.study_entry_run_id
    if org_slug is not None:
        from app.services.org_portal import org_entry_target

        tenant_id, run_id_raw = org_entry_target(org_slug, "study")
    if not tenant_id or not run_id_raw:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "study entry is not configured: AIW_STUDY_ENTRY_TENANT_ID and "
                "AIW_STUDY_ENTRY_RUN_ID must both be set"
            ),
        )
    run_id = UUID(run_id_raw)
    token = derive_study_entry_launch_token(
        run_id=run_id,
        connect_participant_id=connect_participant_id,
    )
    start_url = f"/assessment/start?token={token}"
    presented_ref = {
        "participant_id": connect_participant_id,
        "assignment_id": connect_assignment_id,
        "project_id": connect_project_id,
    }
    alias = hash_assessment_launch_token(f"study-entry-alias:{token}")[:12]
    principal = PrincipalContext(
        tenant_id=tenant_id,
        user_id=f"study_entry_{alias}",
        actor_type="candidate_launch",
        roles=("candidate",),
        shared_tier_only=org_slug is not None,
    )

    def _find_existing() -> dict[str, Any]:
        try:
            return _find_participant_by_token(token)
        except HTTPException as exc:
            if exc.status_code != status.HTTP_404_NOT_FOUND:
                raise
        # Revocation rotates the token; the governed Connect identity remains.
        with with_principal(principal), get_session_for_current_tenant() as db:
            row = db.scalar(select(AssessmentParticipantModel).where(
                AssessmentParticipantModel.organization_id == tenant_id,
                AssessmentParticipantModel.run_id == str(run_id),
                AssessmentParticipantModel.source_session_id.is_(None),
                AssessmentParticipantModel.__table__.c.study_entry_participant_id
                == connect_participant_id,
            ).order_by(AssessmentParticipantModel.created_at.desc()).limit(1))
            if row is not None:
                return _participant_payload_from_row(row)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="assessment link not found")

    def _resume_if_ref_matches(payload: dict[str, Any]) -> AssessmentParticipant:
        # The participantId alone must not be enough to resume someone else's
        # session: the full stored external_ref has to match what this caller
        # presented, and a mismatch is indistinguishable from an unknown link.
        stored_ref = (payload.get("launch_metadata") or {}).get("external_ref") or {}
        stored = "\x1f".join(str(stored_ref.get(key) or "") for key in sorted(presented_ref))
        presented = "\x1f".join(str(presented_ref[key]) for key in sorted(presented_ref))
        if (
            not hmac.compare_digest(stored.encode("utf-8"), presented.encode("utf-8"))
            or (org_slug is not None and (
                payload["organization_id"] != tenant_id or payload["run_id"] != str(run_id)
            ))
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="assessment link not found",
            )
        # L541: the launch order: revocation, then a retired frozen protocol, then the expiry freeze.
        with with_principal(principal):
            require_launch_accessible(payload)
            current = _resolve_current_attempt_participant(
                payload, tenant_id=tenant_id,
                candidate_id=str((payload.get("launch_metadata") or {}).get("candidate_id") or ""),
            )
            require_launch_accessible(current)
        return _participant_from_payload(payload, start_url=start_url)

    try:
        existing = _find_existing()
    except HTTPException as exc:
        if exc.status_code != status.HTTP_404_NOT_FOUND:
            raise
    else:
        return _resume_if_ref_matches(existing), False

    # The label/email never carry the raw Connect id (staff-visible surfaces);
    # a short HMAC-derived alias keeps rows distinguishable while the governed
    # ids live only in launch_metadata.external_ref.
    try:
        with with_principal(principal):
            participant = create_assessment_participant(
                tenant_id=tenant_id,
                run_id=run_id,
                participant_label=f"Connect participant {alias}",
                participant_email=f"study-{alias}@example.invalid",
                launch_token=token,
                external_ref=presented_ref,
            )
    except IntegrityError as integrity_error:
        # Recover only from the concurrent first-arrival race on the unique
        # launch_token_hash index — the winner's row is the session. Any other
        # integrity failure (FK, trigger, unrelated constraint) leaves no row
        # to refetch and must propagate, not masquerade as an unknown link.
        try:
            existing = _find_existing()
        except HTTPException as refetch_error:
            if refetch_error.status_code == status.HTTP_404_NOT_FOUND:
                raise integrity_error from None
            raise
        return _resume_if_ref_matches(existing), False
    return participant, True


def _open_entry_run(org_slug: str | None) -> tuple[str, UUID]:
    from app.services.tryout import open_entry_target
    from app.services.org_portal import org_entry_target

    tenant_id, run_id_raw = (org_entry_target(org_slug, 'open') if org_slug is not None
                             else open_entry_target(get_settings().open_entry_org_slug))
    return tenant_id, UUID(run_id_raw)


def _open_entry_version(run: dict[str, Any], duration: int | None) -> str:
    selection = [run["id"], run["task_family_id"], run["attempt_keys"], duration]
    return hash_assessment_launch_token(f"open-entry-view:v1:{json.dumps(selection)}")


def _match_open_visitor(payload: dict[str, Any], *, visitor_id: str, tenant_id: str, run_id: UUID) -> None:
    stored = (payload.get("launch_metadata") or {}).get("external_ref") or {}
    presented = {"visitor_id": visitor_id}
    if (
        not hmac.compare_digest(json.dumps(stored, sort_keys=True).encode(), json.dumps(presented).encode())
        or payload["organization_id"] != tenant_id
        or payload["run_id"] != str(run_id)
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="assessment link not found")


def _open_visit_session(visitor_id: str, tenant_id: str, run_id: UUID):
    token = derive_open_entry_launch_token(run_id=run_id, visitor_id=visitor_id)
    try:
        root = _find_participant_by_token(token)
    except HTTPException as exc:
        if exc.status_code != status.HTTP_404_NOT_FOUND:
            raise
        return None
    _match_open_visitor(root, visitor_id=visitor_id, tenant_id=tenant_id, run_id=run_id)
    candidate_id = str((root.get("launch_metadata") or {}).get("candidate_id") or "")
    current = _resolve_current_attempt_participant(root, tenant_id=tenant_id, candidate_id=candidate_id)
    for attempt in {root["id"]: root, current["id"]: current}.values():
        if attempt.get("revoked_at"):
            return None
        if assessment_participant_expired(attempt, include_void=True):
            session_id = attempt.get("session_id")
            pending = session_repository.get_session(UUID(session_id)) if session_id else None
            # Explicit entry finalizes a due attempt before deciding whether the journey expires.
            if pending is None or pending.status == "void" or not session_time_expired(pending):
                return None
    expires_at = _parse_datetime(current.get("launch_expires_at"))
    if expires_at is None or expires_at <= _now():
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="assessment link expired")
    session_id = current.get("session_id") or root.get("session_id")
    session = session_repository.get_session(UUID(session_id)) if session_id else None
    if session is not None:
        if session.tenant_id != tenant_id or session.candidate_id != candidate_id:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="assessment session is unavailable for this participant")
        return session, current
    return None


# Matches the candidate launch page's current-attempt event predicate. The read
# here works before candidate authentication, when the page cannot read events.
_NON_ACTIVITY_EVENTS = ASSESSMENT_PREFLIGHT_BOOTSTRAP_EVENTS | {
    "session_started", "session_timebox_started", "session_timebox_tour_deferred", "cowork_tour_terminated",
}


def _has_candidate_work(events: list[dict[str, Any]]) -> bool:
    return any(
        (event.get("payload") or {}).get("actor_type") != "system"
        if event["event_type"] == WORKSPACE_DELIVERABLE_SELECTION_EVENT
        else event["event_type"] not in _NON_ACTIVITY_EVENTS
        for event in events
    )


def inspect_open_entry(*, visitor_id: str | None, org_slug: str | None) -> OpenEntryView:
    """Read the existing launch form's presentation before any participant is issued."""
    tenant_id, run_id = _open_entry_run(org_slug)
    principal = PrincipalContext(
        tenant_id=tenant_id, user_id="open_entry", actor_type="candidate_launch", roles=("candidate",),
        shared_tier_only=True,
    )
    with with_principal(principal):
        run = _get_run_payload(run_id, tenant_id=tenant_id)
        family = _task_family_for_run(run, tenant_id=tenant_id)
        run_duration = family.governance_policy.get("duration_minutes")
        version = _open_entry_version(run, run_duration)
        visit = _open_visit_session(visitor_id, tenant_id, run_id) if visitor_id else None
        mode = "begin"
        resume_key = resume_surface = None
        if visit is not None:
            session, current = visit
            current_session = current.get("session_id") is not None
            events = session_repository.list_events(session.id) if current_session else []
            if has_candidate_preflight_acknowledgement(session.id, events=events):
                if _has_candidate_work(events):
                    mode = "continue"
                needs_finalization = session.status not in {"submitted", "scored"} and session_time_expired(session)
                needs_protocol_check = (session.status in CANDIDATE_MUTABLE_SESSION_STATUSES
                                        and skips_finalization(session.instrument_snapshot))
                can_reopen = not needs_finalization and not needs_protocol_check
                if can_reopen:
                    try:
                        plan = frozen_instrument_workspace_seed_plan(session.instrument_snapshot, tenant_id=tenant_id)
                        can_reopen = has_complete_workspace_seed(str(session.id), plan, events=events)
                    except SourcePackWorkspaceSeedError:
                        can_reopen = False
                if can_reopen:
                    resume_key = sha256(str(session.id).encode()).hexdigest()
                    resume_surface = ("feedback" if current.get("attempt_role") == "final_memo"
                                      and current.get("submitted_at") else "launch")
            duration = session.policy.get("time_limit_minutes")
            second_task = current.get("attempt_role") == "baseline_evidence"
        else:
            if run["status"] == "closed":
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="assessment run is closed")
            require_launchable_family(family)
            duration = run_duration
            second_task = len(_run_attempt_keys(run)) > 1
        if duration is not None and (type(duration) is not int or duration < 1):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Assessment family governance duration is invalid.")
        return OpenEntryView(mode=mode, time_limit_minutes=duration, second_task=second_task, version=version,
                             resume_key=resume_key, resume_surface=resume_surface)


def enter_open_participant(
    *, visitor_id: str, org_slug: str | None = None, view_version: str | None = None,
) -> tuple[AssessmentParticipant, bool]:
    """Find or create an open visitor on the server-configured tenant and run."""
    tenant_id, run_id = _open_entry_run(org_slug)
    token = derive_open_entry_launch_token(run_id=run_id, visitor_id=visitor_id)
    start_url = f"/assessment/start?token={token}"
    presented_ref = {"visitor_id": visitor_id}
    alias = hash_assessment_launch_token(f"open-entry-alias:{token}")[:12]
    principal = PrincipalContext(
        tenant_id=tenant_id,
        user_id=f"open_entry_{alias}",
        actor_type="candidate_launch",
        roles=("candidate",),
        shared_tier_only=True,
    )
    if view_version is not None:
        with with_principal(principal):
            run = _get_run_payload(run_id, tenant_id=tenant_id)
            family = _task_family_for_run(run, tenant_id=tenant_id)
        if not hmac.compare_digest(view_version, _open_entry_version(run, family.governance_policy.get("duration_minutes"))):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="open_entry_view_changed")

    def _resume_if_ref_matches(payload: dict[str, Any]) -> AssessmentParticipant:
        _match_open_visitor(payload, visitor_id=visitor_id, tenant_id=tenant_id, run_id=run_id)
        return _participant_from_payload(payload, start_url=start_url)

    try:
        existing = _find_participant_by_token(token)
    except HTTPException as exc:
        if exc.status_code != status.HTTP_404_NOT_FOUND:
            raise
    else:
        resumed = _resume_if_ref_matches(existing)
        from app.services.session_timebox import freeze_expired_session_if_due

        with with_principal(principal):
            current = _resolve_current_attempt_participant(
                existing, tenant_id=tenant_id,
                candidate_id=str((existing.get("launch_metadata") or {}).get("candidate_id") or ""),
            )
            attempts = list({existing["id"]: existing, current["id"]: current}.values())
            # A revoked or expired attempt leads to a new link, so the family check runs before the revoke and the
            # token release below. The due freeze runs first, as in the revoke: a session it submits still resumes.
            for attempt in attempts:
                if attempt.get("session_id") and not attempt.get("revoked_at"):
                    freeze_expired_session_if_due(attempt["session_id"], tenant_id=tenant_id, submit_source="autorevoke")
            if any(attempt.get("revoked_at") or assessment_participant_expired(attempt, include_void=True)
                   for attempt in attempts):
                require_launchable_family(_task_family_for_run(_get_run_payload(run_id, tenant_id=tenant_id),
                                                               tenant_id=tenant_id))
            expired = False
            for attempt in attempts:
                revoked, _ = revoke_assessment_participant(
                    tenant_id=tenant_id, run_id=run_id, participant_id=UUID(attempt["id"]),
                    revoked_by_user_id=ASSESSMENT_AUTOREVOKE_ACTOR_ID,
                    reason=ASSESSMENT_AUTOREVOKE_REASON, only_if_expired=True,
                )
                expired = expired or revoked.revoked_at is not None
            if expired and not store.assessment_participants[UUID(existing["id"])]["revoked_at"]:
                # Task 1 may be finished while Task 2 expires. Release the stable
                # entry token without revoking Task 1 or discarding its score.
                with get_session_for_current_tenant() as db:
                    db.execute(update(AssessmentParticipantModel).where(
                        AssessmentParticipantModel.id == existing["id"],
                        AssessmentParticipantModel.organization_id == tenant_id,
                        AssessmentParticipantModel.launch_token_hash == _hash_token(token),
                    ).values(launch_token_hash=_hash_token(_new_launch_token())))
                    db.commit()
        if not expired:
            return resumed, False

    try:
        with with_principal(principal):
            participant = create_assessment_participant(
                tenant_id=tenant_id,
                run_id=run_id,
                participant_label=f"Open visitor {alias}",
                participant_email=f"open-{alias}@example.invalid",
                launch_token=token,
                external_ref=presented_ref,
            )
    except IntegrityError as integrity_error:
        try:
            existing = _find_participant_by_token(token)
        except HTTPException as refetch_error:
            if refetch_error.status_code == status.HTTP_404_NOT_FOUND:
                raise integrity_error from None
            raise
        return _resume_if_ref_matches(existing), False
    return participant, True
