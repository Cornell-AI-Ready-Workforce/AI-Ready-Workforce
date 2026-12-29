"""Reset the first invitation under the same locks as launch and finalization."""

import hmac
import re
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select

from app.core import assessment_runs_common as clock
from app.core.candidate_session import CANDIDATE_MUTABLE_SESSION_STATUSES
from app.db.platform_operator_audit import append_operator_audit_in_session
from app.models.assessments import EmployeeLinkModel, EmployeeUploadBatchModel
from app.models.organizations import OrganizationModel
from app.repositories.session_clock import session_started_in
from app.repositories.session_reads import lock_session, refuse_retired_frozen_protocol
from app.repositories.session_writes import reopen_autorevoked_employee_session
from app.repositories.store import store
from app.schemas.org_portal import EmployeeResetRequest, EmployeeResetResponse
from app.services.assessment_launch_insert import require_launchable_family
from app.services.assessment_launch_tokens import closed_employee_digest, derive_employee_launch_token, hash_assessment_launch_token
from app.services.assessment_runs_protocol import _published_task_family
from app.services.assessment_runs_records import _lock_run_row, ensure_autorevoke_audit, lock_participant_session_first
from app.services.assessment_runs_tokens import _launch_expires_at
from app.services.org_portal import active_config, require_active_organization, shared_portal_session


def _refusal(code: str, status: int = 409):
    return HTTPException(status, {"error_code": code, "detail": code})


def _lock_invitation(db, tenant_id, email):
    result = db.execute(
        select(EmployeeLinkModel, EmployeeUploadBatchModel.run_id)
        .join(EmployeeUploadBatchModel, EmployeeUploadBatchModel.id == EmployeeLinkModel.batch_id)
        .where(EmployeeLinkModel.tenant_id == tenant_id, EmployeeUploadBatchModel.tenant_id == tenant_id,
               EmployeeLinkModel.email == email)
    ).one_or_none()
    if not result:
        raise _refusal("employee_task_not_found", 404)
    link, run_id = result
    # A new session claim also locks the run before it binds the participant.
    run = _lock_run_row(db, run_id=UUID(run_id), tenant_id=tenant_id)
    row = lock_participant_session_first(db, link.participant_id, tenant_id=tenant_id, run_id=run_id)
    if (row is None or row.is_preview or not row.launch_metadata.get("employee_link")
            or row.source_session_id or row.attempt_index not in (None, 1)
            or row.attempt_role not in (clock.ASSESSMENT_ATTEMPT_ROLE_SINGLE, clock.ASSESSMENT_ATTEMPT_ROLE_BASELINE)):
        raise _refusal("employee_task_not_found", 404)
    if run.status == "closed":
        raise _refusal("assessment_run_closed")
    if row.submitted_at or row.scored_at or row.score_job_id:
        raise _refusal("employee_task_started")
    if row.revoked_at and (
        not row.session_id or row.revoked_by_user_id != clock.ASSESSMENT_AUTOREVOKE_ACTOR_ID
        or row.revoke_reason != clock.ASSESSMENT_AUTOREVOKE_REASON
    ):
        raise _refusal("employee_task_unavailable")

    if row.session_id:
        session = lock_session(db, tenant_id, row.session_id)
        if (session is None or session.raw_content_purged_at or session.candidate_id != row.launch_metadata["candidate_id"]
                or session.policy.get("assessment_participant_id") != row.id or session.policy.get("is_preview")):
            raise _refusal("employee_task_unavailable")
        if session.status in {"submitted", "scored", "completed"} or session_started_in(db, row.session_id):
            raise _refusal("employee_task_started")
        if session.status not in ({"void"} if row.revoked_at else CANDIDATE_MUTABLE_SESSION_STATUSES):
            raise _refusal("employee_task_unavailable")
        refuse_retired_frozen_protocol(session.scoring_protocol)
    else:
        require_launchable_family(_published_task_family(UUID(run.task_family_id), tenant_id=tenant_id, db=db))

    token = derive_employee_launch_token(tenant_id=tenant_id, batch_id=link.batch_id, participant_id=row.id)
    digest = hash_assessment_launch_token(token)
    # Older closures stored a random hex digest. They can only rederive the link as before.
    legacy = row.revoked_at and re.fullmatch(r"[0-9a-f]{64}", row.launch_token_hash)
    expected = closed_employee_digest(digest) if row.revoked_at else digest
    if not legacy and not hmac.compare_digest(row.launch_token_hash, expected):
        raise _refusal("employee_link_mismatch")
    return row, digest


def reset_employee_task(tenant_id: str, payload: EmployeeResetRequest, *, actor_id: str, role: str) -> EmployeeResetResponse:
    with shared_portal_session(tenant_id, write=not payload.dry_run) as db:
        org = db.scalar(select(OrganizationModel).where(OrganizationModel.id == tenant_id).with_for_update(read=True))
        require_active_organization(org, 409)
        active_config(db, tenant_id)
        row, digest = _lock_invitation(db, tenant_id, payload.email)
        now = clock._now()
        result = EmployeeResetResponse(dry_run=payload.dry_run, expires_at=_launch_expires_at(now))
        if payload.dry_run:
            return result

        if row.revoked_at:
            ensure_autorevoke_audit(db, row)
            if not reopen_autorevoked_employee_session(db, tenant_id, row.session_id, now):
                raise _refusal("employee_task_unavailable")
            row.revoked_at = row.revoked_by_user_id = row.revoke_reason = None
            row.launch_token_hash = digest
        metadata = dict(row.launch_metadata)
        metadata.pop("expired_at", None)
        if row.session_id:
            # Keep the session, but start its next 24 hours only on the first return.
            row.launched_at = None
            metadata["employee_reset_pending"] = True
        row.launch_metadata = metadata
        row.launch_expires_at = result.expires_at
        row.updated_at = now
        store.audit_logs.append_in_session(db, {
            "tenant_id": tenant_id, "actor_role": role, "created_at": now, "action": "employee_task_reset",
            "resource_type": "assessment_participant", "resource_id": row.id,
            "metadata": {"actor_id": actor_id, **({"reason": payload.reason} if payload.reason else {})},
        })
        if role == "operator":
            append_operator_audit_in_session(
                db, actor_subject=actor_id, action="employee_task_reset", outcome="success", target_tenant_id=tenant_id,
            )
        return result
