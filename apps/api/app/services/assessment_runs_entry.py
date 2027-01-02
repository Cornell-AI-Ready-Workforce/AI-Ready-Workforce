from __future__ import annotations

import hmac
import json
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.principal_context import PrincipalContext, with_principal
from app.db.router import (
    get_session_for_current_tenant,
)
from app.models.assessments import (
    AssessmentParticipantModel,
)

from app.schemas.assessments import (
    AssessmentParticipant,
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
    freeze_before_autorevoke,
)
from app.services.assessment_reentry import require_launch_accessible
from app.services.assessment_runs_protocol import _task_family_for_run
from app.core.assessment_runs_common import (
    ASSESSMENT_AUTOREVOKE_ACTOR_ID,
    ASSESSMENT_AUTOREVOKE_REASON,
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


def verify_study_scoring_unit() -> None:
    """Check the configured study before this API revision accepts traffic."""
    from aiw_scoring.engine_api import unit_sha256

    settings = get_settings()
    tenant = settings.study_entry_tenant_id
    run_id = settings.study_entry_run_id
    expected = settings.study_scoring_unit_sha256
    if not any((tenant, run_id, expected)):
        return
    if not tenant or not run_id or not expected:
        raise RuntimeError("study_entry_configuration_incomplete")
    principal = PrincipalContext(tenant_id=tenant, user_id="study_release_check", actor_type="candidate_launch")
    with with_principal(principal):
        run = _get_run_payload(UUID(run_id), tenant_id=tenant)
        family = _task_family_for_run(run, tenant_id=tenant)
        require_launchable_family(family)
        unit = family.scoring_unit
        if unit is None or unit_sha256(unit.model_dump(mode="json")) != expected:
            raise RuntimeError("study_scoring_unit_mismatch")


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
        from app.services.org_entry import org_entry_target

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


def enter_open_participant(
    *, visitor_id: str, org_slug: str | None = None, key: str | None = None,
) -> tuple[AssessmentParticipant, bool]:
    """Find or create an open visitor on the server-configured tenant and run."""
    settings = get_settings()
    from app.services.tryout import open_entry_target
    from app.services.org_entry import org_entry_target

    if org_slug is not None:
        if key is not None:
            raise HTTPException(422, "Keyed entry requires the shared host")
        tenant_id, run_id_raw = org_entry_target(org_slug, "open")
    else:
        tenant_id, run_id_raw = open_entry_target(settings.open_entry_org_slug, key)
    run_id = UUID(run_id_raw)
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

    def _resume_if_ref_matches(payload: dict[str, Any]) -> AssessmentParticipant:
        stored_ref = (payload.get("launch_metadata") or {}).get("external_ref") or {}
        stored = json.dumps(stored_ref, sort_keys=True).encode("utf-8")
        presented = json.dumps(presented_ref, sort_keys=True).encode("utf-8")
        if (
            not hmac.compare_digest(stored, presented)
            or payload["organization_id"] != tenant_id
            or payload["run_id"] != str(run_id)
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="assessment link not found",
            )
        return _participant_from_payload(payload, start_url=start_url)

    try:
        existing = _find_participant_by_token(token)
    except HTTPException as exc:
        if exc.status_code != status.HTTP_404_NOT_FOUND:
            raise
    else:
        resumed = _resume_if_ref_matches(existing)

        with with_principal(principal):
            current = _resolve_current_attempt_participant(
                existing, tenant_id=tenant_id,
                candidate_id=str((existing.get("launch_metadata") or {}).get("candidate_id") or ""),
            )
            attempts = list({existing["id"]: existing, current["id"]: current}.values())
            # A revoked or expired attempt leads to a new link, so the family check runs before the revoke and the
            # token release below. The due freeze runs first, as in the revoke: a session it submits still resumes.
            for attempt in attempts:
                freeze_before_autorevoke(attempt)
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
