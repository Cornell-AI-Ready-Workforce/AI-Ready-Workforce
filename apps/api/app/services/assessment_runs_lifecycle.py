from __future__ import annotations

from contextlib import nullcontext

from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException, status

from app.core.principal_context import PrincipalContext, with_principal
from app.db.router import (
    get_session_for_current_tenant,
)

from app.schemas.assessments import (
    AssessmentLaunchResponse,
    AssessmentParticipant,
)
from app.schemas.contracts import (
    AssessmentRun,
    AssessmentRunPolicy,
    AssessmentRunPolicyPatch,
)
from app.schemas.task_families import (
    TaskFamily,
)
from app.services.assessment_launch_insert import require_launchable_family
from app.services.job_errors import job_error_detail
from app.repositories.runtime import (
    case_repository,
)
from app.repositories.session_reads import session_gates
from app.repositories.store import store
from app.services.assessment_runs import (
    _launch_assessment_session_for_participant,
    _participant_from_payload,
)
from app.services.assessment_runs_access import (
    _find_participant_by_token,
    _raise_if_participant_revoked,
    _resolve_current_attempt_participant,
)
from app.core.assessment_runs_common import (
    ASSESSMENT_ATTEMPT_ROLE_BASELINE,
    ASSESSMENT_ATTEMPT_ROLE_SINGLE,
    _now,
    logger,
)
from app.services.assessment_runs_preflight import (
    _PREVIEW_FAMILY_STATUSES,
)
from app.services.assessment_runs_protocol import (
    _published_task_family,
    _run_attempt_keys,
    _task_family_for_run,
)
from app.services.assessment_runs_records import (
    _AssessmentRunClosedDuringMutationError,
    _get_run_payload,
    _insert_participant_for_active_run,
    _insert_preview_participant,
    _lock_active_run_row,
    _lock_run_row,
    _participant_model_from_payload,
    _participant_payloads,
    _run_payload_from_row,
    _run_payloads,
    _update_active_participant,
)
from app.services.assessment_runs_tokens import (
    require_transfer_study_return,
    _hash_token,
    _launch_expires_at,
    _new_launch_token,
)
from app.services.assessment_runs_assignment import run_arm_refusal


def _selected_attempt_keys(
    task_family: TaskFamily,
    requested: list[str] | None,
) -> list[str]:
    declared = [attempt.key for attempt in task_family.flow_config.attempts]
    if requested is None:
        return declared
    selected = [key.strip() for key in requested if key.strip()]
    if not selected or len(selected) != len(set(selected)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="attempt_keys must contain a non-empty, duplicate-free selection.",
        )
    if selected == declared:
        return selected
    if (
        selected == declared[:1]
        and task_family.flow_config.allow_single_attempt
    ):
        return selected
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=(
            "attempt_keys must use the family's declared protocol or its "
            "permitted first-attempt-only subset."
        ),
    )


def create_assessment_run(
    *,
    tenant_id: str,
    title: str,
    status_value: str,
    created_by: str,
    task_family_id: UUID,
    attempt_keys: list[str] | None,
    policy: AssessmentRunPolicy,
    panel_study: bool = False,
    db=None,
) -> AssessmentRun:
    owns_transaction = db is None
    with (get_session_for_current_tenant() if owns_transaction else nullcontext(db)) as db:
        task_family = _published_task_family(task_family_id, tenant_id=tenant_id, db=db)
        selected_attempts = _selected_attempt_keys(task_family, attempt_keys)
        if policy.transfer_study_project_id is not None and not (
            panel_study and len(selected_attempts) == 2
            and policy.condition_assignment == "randomized" and policy.improvement_bonus
        ):
            raise HTTPException(409, "transfer_study_requires_two_randomized_panel_tasks_with_bonus")
        refusal = run_arm_refusal(len(selected_attempts), policy.condition_assignment, policy.feedback_condition)
        if refusal:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=refusal)
        now = _now()
        run = AssessmentRun(
            tenant_id=tenant_id,
            task_family_id=task_family.id,
            attempt_keys=selected_attempts,
            policy=policy,
            title=title,
            status=status_value,
            panel_study=panel_study,
            created_by=created_by,
            created_at=now,
            updated_at=now,
        )
        store.assessment_runs.set_in_session(db, run.id, run.model_dump(mode="json"))
        if owns_transaction:
            db.commit()
        else:
            db.flush()
    return run


def update_assessment_run(
    *,
    run_id: UUID,
    tenant_id: str,
    status_value: str | None,
    policy_patch: AssessmentRunPolicyPatch | None,
) -> tuple[AssessmentRun, bool]:
    with get_session_for_current_tenant() as db:
        row = _lock_run_row(
            db,
            run_id=run_id,
            tenant_id=tenant_id,
        )
        already_closed = row.status == "closed"
        if policy_patch is not None:
            if already_closed:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="assessment run is closed",
                )
            current_policy = AssessmentRunPolicy.model_validate(row.policy or {})
            if current_policy.transfer_study_project_id is not None:
                raise HTTPException(409, "transfer_study_policy_locked")
            changes = policy_patch.model_dump(exclude_none=True)
            policy = current_policy.model_copy(update=changes)
            if {"feedback_condition", "condition_assignment"} & changes.keys():
                refusal = run_arm_refusal(len(row.attempt_keys), policy.condition_assignment, policy.feedback_condition)
                if refusal:
                    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=refusal)
            row.policy = policy.model_dump(mode="json")
            row.updated_at = _now()
        if status_value == "closed" and not already_closed:
            row.status = "closed"
            row.updated_at = _now()
            db.flush()
        updated = AssessmentRun.model_validate(_run_payload_from_row(row))
        db.commit()
    if status_value != "closed":
        return updated, False
    # WS19 P-3 (D87): run close is the abandonment-disposition moment — every
    # started in-flight session submits its last committed state (partial
    # completion). Runs after the close commit and also on a repeat close, so
    # a sweep interrupted mid-loop heals on retry (finalization is idempotent
    # per session). The closed run already refuses launches, so never-started
    # sessions are inert and stay untouched.
    from app.services.session_timebox import finalize_session_for_run_close

    sweep_errors: list[str] = []
    session_ids = [
        str(payload["session_id"])
        for payload in _participant_payloads(run_id, tenant_id)
        if payload.get("session_id")
    ]
    with get_session_for_current_tenant() as db:
        gates = session_gates(db, tenant_id, session_ids)
    for session_id_value in session_ids:
        # A scored or void session never changes at close, so it needs no full read.
        gate = gates.get(session_id_value)
        if gate is not None and gate.status in {"scored", "void"}:
            continue
        try:
            finalize_session_for_run_close(
                str(session_id_value), tenant_id=tenant_id
            )
        except Exception as exc:
            logger.exception(
                "run_close_finalization_failed: %s", job_error_detail(exc),
                extra={"run_id": str(run_id), "session_id": str(session_id_value)},
            )
            sweep_errors.append(str(session_id_value))
    if sweep_errors:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                "assessment run closed but session finalization failed for "
                f"{len(sweep_errors)} session(s); retry the close to re-sweep"
            ),
        )
    return updated, not already_closed


def list_assessment_runs(*, tenant_id: str) -> list[AssessmentRun]:
    items = [AssessmentRun.model_validate(payload) for payload in _run_payloads(tenant_id)]
    return sorted(items, key=lambda item: item.created_at, reverse=True)


def assessment_participant_payload(
    *, run: AssessmentRun, task_family: TaskFamily, tenant_id: str,
    participant_label: str, participant_email: str, launch_token: str,
    participant_id: UUID | None = None, external_ref: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Build invitation defaults without reading or locking persistence.

    Every new participant link passes here (run participants, employee upload, study and open entry), so a family
    that launch would refuse gets no link: a retired protocol, then a missing scoring unit, before any write."""
    require_launchable_family(task_family)
    selected_attempts = _run_attempt_keys({"attempt_keys": run.attempt_keys})

    token = launch_token
    now = _now()
    participant_id = participant_id or uuid4()
    candidate_id = f"assessment_{participant_id.hex}"
    is_two_attempt = len(selected_attempts) > 1
    attempt_group_id = uuid4() if is_two_attempt else None
    first_attempt = next(
        attempt
        for attempt in task_family.flow_config.attempts
        if attempt.key == selected_attempts[0]
    )
    payload = {
        "id": str(participant_id),
        "organization_id": tenant_id,
        "run_id": str(run.id),
        "task_family_id": str(task_family.id),
        "is_preview": False,
        "session_id": None,
        "participant_label": participant_label,
        "participant_email": participant_email,
        "launch_token_hash": _hash_token(token),
        "launch_metadata": (
            {"candidate_id": candidate_id, "external_ref": external_ref}
            if external_ref is not None
            else {"candidate_id": candidate_id}
        ),
        "attempt_group_id": str(attempt_group_id) if attempt_group_id is not None else None,
        "attempt_index": 1 if is_two_attempt else None,
        "attempt_role": ASSESSMENT_ATTEMPT_ROLE_BASELINE if is_two_attempt else ASSESSMENT_ATTEMPT_ROLE_SINGLE,
        "source_session_id": None,
        "source_pack_variant": first_attempt.pack_variant,
        "launch_expires_at": _launch_expires_at(now).isoformat(),
        "score_job_id": None,
        "launched_at": None,
        "submitted_at": None,
        "scored_at": None,
        "revoked_at": None,
        "revoked_by_user_id": None,
        "revoke_reason": None,
        "debrief_viewed_at": None,
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    return payload


def create_assessment_participant(
    *,
    tenant_id: str,
    run_id: UUID,
    participant_label: str,
    participant_email: str,
    launch_token: str | None = None,
    external_ref: dict[str, str] | None = None,
    db=None,
    participant_id: UUID | None = None,
) -> AssessmentParticipant:
    run_payload = (store.assessment_runs.get_in_session(db, run_id) if db is not None else _get_run_payload(run_id, tenant_id=tenant_id))
    if run_payload is None or run_payload.get("tenant_id", run_payload.get("organization_id")) != tenant_id:
        raise HTTPException(404, "Assessment run not found")
    run = AssessmentRun.model_validate(run_payload)
    project = run.policy.transfer_study_project_id
    if project is not None:
        if (external_ref or {}).get("project_id") != str(project):
            raise HTTPException(404, "assessment link not found")
        require_transfer_study_return(tenant_id, run_id)
    if run.status == "closed":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="assessment run is closed")
    task_family = (_published_task_family(UUID(str(run.task_family_id)), tenant_id=tenant_id, db=db) if db is not None else _task_family_for_run(run_payload, tenant_id=tenant_id))
    token = launch_token if launch_token is not None else _new_launch_token()
    payload = assessment_participant_payload(
        run=run, task_family=task_family, tenant_id=tenant_id, participant_label=participant_label,
        participant_email=participant_email, launch_token=token, participant_id=participant_id,
        external_ref=external_ref,
    )
    try:
        if db is None:
            _insert_participant_for_active_run(payload, run_id=run_id, tenant_id=tenant_id)
        else:
            _lock_active_run_row(db, run_id=run_id, tenant_id=tenant_id)
            db.add(_participant_model_from_payload(payload))
            db.flush()
    except _AssessmentRunClosedDuringMutationError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="assessment run is closed",
        ) from exc
    return _participant_from_payload(
        payload,
        start_url=f"/assessment/start?token={token}",
    )


def create_assessment_preview_session(
    *,
    task_family_id: UUID,
    tenant_id: str,
) -> AssessmentLaunchResponse:
    task_family = case_repository.get_task_family(task_family_id)
    case = (
        case_repository.get_case(task_family.case_id)
        if task_family is not None
        else None
    )
    if task_family is None or case is None or case.tenant_id != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task family not found.",
        )
    if task_family.status not in _PREVIEW_FAMILY_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Task family cannot be previewed in its current status; "
                "generate the family before opening a preview."
            ),
        )
    if not task_family.flow_config.attempts:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Task family has no previewable attempt.",
        )
    # Before the preview token and participant row, in launch order: a retired protocol, then a missing unit.
    # Launch checks the frozen snapshot again.
    require_launchable_family(task_family)

    token = _new_launch_token()
    now = _now()
    participant_id = uuid4()
    first_attempt = task_family.flow_config.attempts[0]
    payload = {
        "id": str(participant_id),
        "organization_id": tenant_id,
        "run_id": None,
        "task_family_id": str(task_family.id),
        "is_preview": True,
        "session_id": None,
        # COPY? Provisional staff-visible preview participant label.
        "participant_label": "Task family preview",
        "participant_email": f"preview-{participant_id.hex}@example.invalid",
        "launch_token_hash": _hash_token(token),
        "launch_metadata": {
            "candidate_id": f"assessment_preview_{participant_id.hex}",
        },
        "attempt_group_id": None,
        "attempt_index": None,
        "attempt_role": ASSESSMENT_ATTEMPT_ROLE_SINGLE,
        "source_session_id": None,
        "source_pack_variant": first_attempt.pack_variant,
        "launch_expires_at": _launch_expires_at(now).isoformat(),
        "score_job_id": None,
        "launched_at": None,
        "submitted_at": None,
        "scored_at": None,
        "revoked_at": None,
        "revoked_by_user_id": None,
        "revoke_reason": None,
        "debrief_viewed_at": None,
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    _insert_preview_participant(payload)
    launch, created = launch_assessment_session(token=token)
    if not created:
        raise RuntimeError("assessment_preview_launch_was_not_created")
    return launch


def launch_assessment_session(*, token: str, org_slug: str | None = None) -> tuple[AssessmentLaunchResponse, bool]:
    participant_payload = _find_participant_by_token(token)
    employee_link = bool((participant_payload.get("launch_metadata") or {}).get("employee_link"))
    # A first employee-link start needs an active organization; a started candidate continues.
    new_employee_start = employee_link and not participant_payload.get("session_id")
    if employee_link:
        from app.services.employee_links import validate_employee_invitation

        validate_employee_invitation(participant_payload, org_slug)
    _raise_if_participant_revoked(participant_payload)
    tenant_id = participant_payload["organization_id"]
    candidate_id = str((participant_payload.get("launch_metadata") or {}).get("candidate_id") or "")
    if not candidate_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            # COPY? Provisional candidate-facing launch error.
            detail="assessment participant candidate identity is missing",
        )

    principal = PrincipalContext(
        tenant_id=tenant_id,
        user_id=candidate_id,
        actor_type="candidate_launch",
        roles=("candidate",),
        shared_tier_only=employee_link,
    )
    with with_principal(principal):
        token_participant_id = str(participant_payload["id"])
        participant_payload = _resolve_current_attempt_participant(
            participant_payload,
            tenant_id=tenant_id,
            candidate_id=candidate_id,
        )
        return _launch_assessment_session_for_participant(
            participant_payload,
            tenant_id=tenant_id,
            candidate_id=candidate_id,
            source_feedback_on_reaction_required=(
                str(participant_payload["id"]) != token_participant_id
            ),
            require_active_organization=new_employee_start,
        )


def regenerate_assessment_link(*, participant_id: UUID, tenant_id: str) -> AssessmentParticipant:
    payload = store.assessment_participants.get(participant_id)
    if payload is None or payload["organization_id"] != tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="assessment participant not found")
    if payload.get("revoked_at"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="assessment participant is revoked",
        )
    if payload.get("session_id"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="assessment session already launched")
    # No session yet, so a launch would make one and check the family first. The row keeps its run's family
    # id (a preview keeps its own).
    require_launchable_family(_task_family_for_run(payload, tenant_id=tenant_id))
    token = _new_launch_token()
    now = _now()
    updated, changed = _update_active_participant(
        participant_id,
        tenant_id=tenant_id,
        expected_token_hash=str(payload["launch_token_hash"]),
        expected_session_id=None,
        updates={
            "launch_token_hash": _hash_token(token),
            "launch_expires_at": _launch_expires_at(now),
            "launch_metadata": {
                **(payload.get("launch_metadata") or {}),
                "expired_at": None,
            },
            "updated_at": now,
        },
    )
    if not changed:
        if updated is not None and updated.get("revoked_at"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="assessment participant is revoked",
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="assessment participant link state changed",
        )
    assert updated is not None
    return _participant_from_payload(
        updated,
        start_url=f"/assessment/start?token={token}",
    )
