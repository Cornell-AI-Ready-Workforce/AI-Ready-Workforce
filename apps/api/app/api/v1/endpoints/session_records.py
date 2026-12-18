from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Query, Response, status

from app.api.deps import (
    require_roles,
)
from app.api.v1.endpoints.session_access import _get_session_for_tenant
from app.api.v1.endpoints.session_html_work_surface import html_work_surface_from_case
from app.api.workspace_access import visible_timebox_fields
from app.core.config import get_settings
from app.core.security import UserContext
from app.events.timebox import PAUSE_EVENTS
from app.repositories.audit import audit
from app.repositories.runtime import case_repository, session_repository
from app.repositories.session_reads import get_session_scenario_slug
from app.schemas.cases import (
    CaseSpec,
)
from app.schemas.contracts import FeedbackInstanceDisplayedRequest
from app.schemas.sessions import (
    CandidateScoringPreflightResponse,
    Session,
    SessionCreate,
    SessionDetail,
    SessionEvent,
    SessionEventListResponse,
    SessionSubmitResponse,
)
from app.services.admin_policy import get_policy
from app.services.assessment_bonus import STEPS_KEYS
from app.services.assessment_launch_insert import insert_launch_session
from app.services.assessment_preflight import (
    has_candidate_preflight_acknowledgement,
    is_assessment_session,
)
from app.services.assessment_runs import (
    assessment_event_coverage,
    assessment_expected_event_groups,
)
from app.services.assessment_runs_attempts import (
    next_assessment_attempt_session_id,
)
from app.services.candidate_scoring_preflight import (
    CANDIDATE_SCORING_WORKER_READY_DETAIL,
    require_candidate_scoring_worker_ready,
)
from app.services.candidate_session_access import (
    require_candidate_session_accessible,
)
from app.services.case_blueprints import hydrate_case_blueprint
from app.services.cowork_brief import (
    CoworkBriefError,
    compute_cowork_brief_from_snapshot,
)
from app.services.cowork_session import is_cowork_workspace_session
from app.services.feedback_instances import record_feedback_instance_displayed
from app.services.instrument_snapshot import (
    InstrumentSnapshotError,
    build_instrument_snapshot,
    require_instrument_snapshot,
)
from app.services.raw_content_retention import (
    redact_evaluator_only_payload_keys,
)
from app.services.session_timebox import (
    freeze_expired_session_if_due,
)
from app.services.source_pack_workspace import (
    SourcePackWorkspaceSeedError,
    frozen_instrument_workspace_seed_plan,
    seed_generated_source_pack_workspace,
)
from app.services.steps_binding import unit_dimensions
from app.services.workspace_dictation import effective_workspace_dictation_mode


@dataclass(frozen=True)
class SubmissionRequirements:
    primary_deliverable_type: str | None = None
    async_oral_defense_required: bool = False


SLIDE_PRIMARY_DELIVERABLE_TYPES = {"slides", "slides_file"}


def _submission_requirements_for_case(
    case: CaseSpec,
    policy: dict,
) -> SubmissionRequirements:
    primary_deliverable_type = None
    policy_primary = policy.get("primary_deliverable_type")
    if isinstance(policy_primary, str) and policy_primary.strip():
        primary_deliverable_type = policy_primary.strip()

    policy_async = policy.get("async_oral_defense_required")
    async_oral_defense_required = policy_async if isinstance(policy_async, bool) else False

    if case is not None:
        summary = hydrate_case_blueprint(case).blueprint_summary
        deliverable_types = set(summary.deliverable_types)
        workspace_modes = set(summary.workspace_modes)
        if primary_deliverable_type is None and "slides" in deliverable_types:
            primary_deliverable_type = "slides"
        if not isinstance(policy_async, bool) and "slides" in deliverable_types and "oral" in workspace_modes:
            async_oral_defense_required = True

    return SubmissionRequirements(
        primary_deliverable_type=primary_deliverable_type,
        async_oral_defense_required=async_oral_defense_required,
    )


def submission_requirements_for_session(session: Session) -> SubmissionRequirements:
    policy = session.policy if isinstance(session.policy, dict) else {}
    primary = policy.get("primary_deliverable_type")
    return SubmissionRequirements(
        primary_deliverable_type=(
            primary.strip()
            if isinstance(primary, str) and primary.strip()
            else None
        ),
        async_oral_defense_required=bool(
            policy.get("async_oral_defense_required", False)
        ),
    )


def primary_deliverable_type_matches(required_type: str | None, deliverable: dict) -> bool:
    if required_type is None:
        return True
    actual_type = str(deliverable.get("deliverable_type") or "").strip()
    if required_type == "slides":
        return actual_type in SLIDE_PRIMARY_DELIVERABLE_TYPES
    return actual_type == required_type


def raw_content_opted_in(policy: dict) -> bool:
    return bool(policy.get("raw_content_opt_in", False))


def redact_session_raw_content(session: Session) -> Session:
    if raw_content_opted_in(session.policy) or not session.final_response:
        return session
    payload = session.model_dump(mode="json")
    payload["final_response"] = None
    return Session.model_validate(payload)


def session_submit_response(
    session: Session,
    *,
    score_job_id: UUID | None,
) -> SessionSubmitResponse:
    redacted = redact_session_raw_content(session)
    return SessionSubmitResponse.model_validate(
        {
            **redacted.model_dump(mode="python"),
            "score_job_id": score_job_id,
        }
    )


def create_session(
    payload: SessionCreate,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "developer")),
) -> Session:
    content = case_repository.get_family_content(payload.task_family_id, tenant_id=user.tenant_id)
    if content is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task family not found")
    task_family = content.family
    if task_family.status != "published":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Task family must be published before a candidate session can start",
        )

    tenant_policy = get_policy(user.tenant_id)
    resolved_policy = dict(payload.policy)
    resolved_policy.setdefault("raw_content_opt_in", tenant_policy.raw_content_default_opt_in)
    resolved_policy.setdefault("retention_ttl_days", tenant_policy.default_retention_ttl_days)
    resolved_policy.setdefault("assistant_mode", "assessment")
    if is_cowork_workspace_session(resolved_policy):
        resolved_policy["direct_edit_capability_version"] = "1.0"
    diagnostics = task_family.generation_diagnostics if task_family is not None else {}
    template_id = diagnostics.get("template_id") if isinstance(diagnostics, dict) else None
    if isinstance(template_id, str) and template_id.strip():
        resolved_policy.setdefault("demo_template_id", template_id.strip())
    requirements = _submission_requirements_for_case(content.case, resolved_policy)
    if requirements.primary_deliverable_type:
        resolved_policy.setdefault("primary_deliverable_type", requirements.primary_deliverable_type)
    if requirements.async_oral_defense_required:
        resolved_policy.setdefault("async_oral_defense_required", True)
        resolved_policy.setdefault("oral_defense_required", False)

    raw_attempt_index = resolved_policy.get("attempt_index")
    try:
        attempt_index = (
            int(raw_attempt_index)
            if raw_attempt_index is not None
            else None
        )
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="flow_config_attempt_index_invalid",
        ) from exc
    try:
        instrument_snapshot = build_instrument_snapshot(
            task_family,
            content=content,
            tenant_id=user.tenant_id,
            attempt_key=payload.attempt_key,
            attempt_index=attempt_index,
            task_variant_id=payload.task_variant_id,
            assistant_mode=str(
                resolved_policy.get("assistant_mode", "assessment")
            ),
            assessment_template_id=(
                resolved_policy["demo_template_id"].strip()
                if isinstance(resolved_policy.get("demo_template_id"), str)
                and resolved_policy["demo_template_id"].strip()
                else None
            ),
            session_policy=resolved_policy,
        )
    except InstrumentSnapshotError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    source_pack_seed_plan = None
    if is_cowork_workspace_session(resolved_policy):
        try:
            source_pack_seed_plan = frozen_instrument_workspace_seed_plan(
                instrument_snapshot,
                tenant_id=user.tenant_id,
            )
        except SourcePackWorkspaceSeedError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        # Freeze the structured cowork brief fields into policy at creation (WS10 B1, D26).
        try:
            resolved_policy["cowork_brief"] = compute_cowork_brief_from_snapshot(
                instrument_snapshot
            )
        except CoworkBriefError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    ttl = int(resolved_policy["retention_ttl_days"])
    if ttl <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="retention_ttl_days must be > 0")
    if ttl > tenant_policy.max_retention_ttl_days:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"retention_ttl_days cannot exceed {tenant_policy.max_retention_ttl_days}",
        )

    session = Session(
        tenant_id=user.tenant_id,
        task_family_id=payload.task_family_id,
        candidate_id=payload.candidate_id,
        policy=resolved_policy,
        instrument_snapshot=instrument_snapshot,
        tool_version_at_decision=get_settings().api_version,
        simulation_spec_id=str(
            instrument_snapshot["simulation_spec"]["id"]
        ),
        simulation_spec_version=str(
            instrument_snapshot["simulation_spec"]["version"]
        ),
    )
    insert_launch_session(session)
    if source_pack_seed_plan is not None:
        seed_generated_source_pack_workspace(str(session.id), source_pack_seed_plan)
    audit(user, "create", "session", str(session.id), {"candidate_id": payload.candidate_id})
    return session


def list_sessions(
    limit: int | None = Query(default=None, ge=1, le=500),
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "developer")),
) -> dict[str, list[Session]]:
    items = [redact_session_raw_content(item) for item in session_repository.list_sessions(user.tenant_id, limit=limit)]
    return {"items": items}


def get_session(
    session_id: UUID,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "candidate")),
) -> SessionDetail:
    session = _get_session_for_tenant(session_id, user.tenant_id)
    if user.role == "candidate" and session.candidate_id != user.user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    if user.role == "candidate":
        frozen = require_candidate_session_accessible(session)
        # At the deadline, the next read freezes the last committed state.
        frozen = frozen or freeze_expired_session_if_due(
            str(session_id), tenant_id=user.tenant_id
        )
        if frozen is not None:
            session = frozen
    try:
        instrument = require_instrument_snapshot(session.instrument_snapshot)
        # The scorer also defaults to four for a missing unit. The session read distinguishes that case.
        dimensions = unit_dimensions(instrument) if "scoring_unit" in instrument else None
    except InstrumentSnapshotError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    payload = redact_session_raw_content(session).model_dump(mode="json")
    policy = dict(payload.get("policy") or {})
    policy["dictation_mode"] = effective_workspace_dictation_mode(payload)
    policy["preflight_acknowledged"] = has_candidate_preflight_acknowledgement(session_id)
    if is_cowork_workspace_session(policy):
        try:
            policy["cowork_brief"] = compute_cowork_brief_from_snapshot(
                instrument,
                session_id=str(session_id),
            )
        except CoworkBriefError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
    payload["policy"] = policy
    payload["next_attempt_session_id"] = next_assessment_attempt_session_id(policy, tenant_id=user.tenant_id)
    payload["scoring_dimensions"] = (
        [key for key in STEPS_KEYS if key in dimensions] if dimensions is not None else None
    )
    payload["task_prompt"] = str(instrument["task_prompt"])
    case_payload = instrument.get("case")
    if not isinstance(case_payload, dict):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="session_instrument_snapshot_malformed:case",
        )
    workspace_modes = case_payload.get("workspace_modes")
    if not isinstance(workspace_modes, list):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="session_instrument_snapshot_malformed:workspace_modes",
        )
    payload["workspace_modes"] = [str(mode) for mode in workspace_modes]
    simulation_spec = instrument.get("simulation_spec")
    if not isinstance(simulation_spec, dict):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="session_instrument_snapshot_malformed:simulation_spec",
        )
    payload["simulation_spec"] = simulation_spec
    payload.update(visible_timebox_fields(session, user))
    if "html" in payload["workspace_modes"]:
        frozen_case = CaseSpec.model_validate(
            {
                key: value
                for key, value in case_payload.items()
                if key != "workspace_modes"
            }
        )
        policy.setdefault(
            "html_work_surface",
            html_work_surface_from_case(frozen_case),
        )
        payload["policy"] = policy
    payload["scenario_slug"] = get_session_scenario_slug(user.tenant_id, str(session.task_family_id))
    return SessionDetail.model_validate(payload)


def list_session_events(
    session_id: UUID,
    limit: int = Query(100, ge=1, le=500),
    cursor: int = Query(0, ge=0),
    event_type: str | None = Query(None),
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "candidate")),
) -> SessionEventListResponse:
    session = _get_session_for_tenant(session_id, user.tenant_id)
    if user.role == "candidate" and session.candidate_id != user.user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    if user.role == "candidate":
        require_candidate_session_accessible(session)

    events = session_repository.list_events(session_id)
    if user.role != "candidate":
        events = [event for event in events if event["event_type"] not in PAUSE_EVENTS]
    if event_type:
        events = [event for event in events if str(event.get("event_type", "")) == event_type]

    total = len(events)
    page = events[cursor : cursor + limit]
    next_cursor = cursor + limit if cursor + limit < total else None

    items = []
    for event in page:
        payload = event.get("payload", {}) if isinstance(event.get("payload"), dict) else {}
        if user.role == "candidate":
            payload = redact_evaluator_only_payload_keys(payload)
        items.append(
            SessionEvent(
                event_type=str(event.get("event_type", "")),
                payload=payload,
                timestamp=event.get("created_at") or datetime.now(timezone.utc).isoformat(),
            )
        )
    return SessionEventListResponse(items=items, next_cursor=next_cursor, limit=limit, total=total)


def score_preflight(
    session_id: UUID,
    user: UserContext = Depends(require_roles("candidate")),
) -> CandidateScoringPreflightResponse:
    session = _get_session_for_tenant(session_id, user.tenant_id)
    if session.candidate_id != user.user_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    require_candidate_session_accessible(session)
    if not is_assessment_session(session):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Candidate score preflight is only available for candidate assessments")
    require_candidate_scoring_worker_ready(user.tenant_id)
    coverage, missing_event_groups = assessment_event_coverage(
        session_repository.list_events(session_id),
    )
    return CandidateScoringPreflightResponse(
        status="ready",
        detail=CANDIDATE_SCORING_WORKER_READY_DETAIL,
        event_coverage=coverage,
        missing_event_groups=missing_event_groups,
        expected_event_groups=assessment_expected_event_groups(),
    )


def feedback_instance_displayed(
    session_id: UUID,
    instance_id: UUID,
    payload: FeedbackInstanceDisplayedRequest,
    user: Annotated[UserContext, Depends(require_roles("candidate"))],
) -> Response:
    record_feedback_instance_displayed(
        session_id=session_id, instance_id=instance_id, tenant_id=user.tenant_id,
        candidate_id=user.user_id, outcome=payload.outcome, failure_code=payload.failure_code,
    )
    return Response(status_code=204)
