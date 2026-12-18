"""Resolve and configure the shared organization's platform tryout entry."""
from datetime import datetime, timezone
from typing import get_args
from uuid import UUID
from fastapi import HTTPException
from sqlalchemy import select
from app.core.config import get_settings
from app.core.principal_context import PrincipalContext, with_principal
from app.db.session import SessionLocal
from app.db.platform_operator_audit import append_operator_audit_in_session
from app.models.assessments import AssessmentRunModel, ScenarioAssignmentModel
from app.models.organizations import OrganizationModel
from app.repositories.store import store
from app.schemas.score_protocols import refuse_retired_protocol
from app.schemas.task_families import TaskFamily
from app.schemas.contracts import AssessmentRunPolicy
from app.services.org_entry import org_entry_target, scenario_unavailable
from app.services.org_portal import organization_by_slug, operator_target, shared_portal_session
from app.services.assessment_launch_insert import require_launchable_family
from app.services.scenarios import assign_scenario
from app.schemas.assessments import TryoutKey
from app.schemas.scenarios import TryoutResponse

PRACTICE_KEYS = set(get_args(TryoutKey)) - {"recovery-day"}


def _active(org_id):
    return select(ScenarioAssignmentModel).where(
        ScenarioAssignmentModel.tenant_id == org_id,
        ScenarioAssignmentModel.removed_at.is_(None),
    )


def open_entry_target(slug, key=None):
    if not slug:
        raise HTTPException(503, 'Open entry organization is not configured: AIW_OPEN_ENTRY_ORG_SLUG must be set')
    try:
        if key is None or key == "recovery-day":
            return org_entry_target(slug, "open", keyed_tryout=key is not None)
        with SessionLocal() as db:
            tenant_id = organization_by_slug(db, slug).id
        principal = PrincipalContext(tenant_id=tenant_id, user_id="open_entry", actor_type="candidate_launch",
                                     roles=("candidate",), shared_tier_only=True)
        with with_principal(principal), shared_portal_session(tenant_id) as db:
            assignment = db.scalar(_active(tenant_id).where(ScenarioAssignmentModel.tryout_key == key))
            if assignment is None:
                raise scenario_unavailable()
            # The composite run FK prevents a key from referencing another tenant's run.
            return tenant_id, assignment.run_id
    except HTTPException as exc:
        if exc.status_code == 404:
            raise HTTPException(503, 'Open entry organization or run is unavailable') from None
        raise


def _organization():
    slug = get_settings().open_entry_org_slug
    if not slug:
        raise HTTPException(503, 'Open entry organization is not configured')
    with SessionLocal() as db:
        return organization_by_slug(db, slug)


def _family(db, assignment):
    # fk_assignment_family keeps the assignment's family in the assignment's organization.
    return TaskFamily.model_validate(store.task_families.get_in_session(db, UUID(str(assignment.task_family_id))))


def _view(db, org, assignment, *, key="recovery-day", dry_run=False, feedback=None):
    run = db.get(AssessmentRunModel, assignment.run_id) if assignment.run_id else None
    policy = AssessmentRunPolicy.model_validate(run.policy) if run else None
    return TryoutResponse(key=key, organization_id=org.id, organization_slug=org.slug,
        scenario_id=assignment.scenario_id, scenario_slug=assignment.scenario_slug,
        source_version=assignment.source_version, run_id=run.id if run else None, mode=assignment.mode,
        condition_assignment=policy.condition_assignment if policy else 'fixed',
        feedback_condition=policy.feedback_condition if policy else feedback, dry_run=dry_run)


def show_tryout(operator):
    org = _organization()
    with operator_target(operator, org.id), shared_portal_session(org.id) as db:
        assignment = db.scalar(_active(org.id).where(ScenarioAssignmentModel.run_id == org.open_entry_run_id))
        if assignment is None:
            raise HTTPException(409, 'Tryout entry has no active scenario assignment')
        refuse_retired_protocol(_family(db, assignment).flow_config.scoring_protocol)
        return _view(db, org, assignment)


def list_tryouts(operator):
    org = _organization()
    with operator_target(operator, org.id), shared_portal_session(org.id) as db:
        rows = db.scalars(_active(org.id).where(
            (ScenarioAssignmentModel.run_id == org.open_entry_run_id) | ScenarioAssignmentModel.tryout_key.is_not(None)
        ).order_by(ScenarioAssignmentModel.tryout_key.nulls_first()))
        entries = []
        for row in rows:
            refuse_retired_protocol(_family(db, row).flow_config.scoring_protocol)
            entries.append(_view(db, org, row, key=row.tryout_key or "recovery-day"))
        return entries


def _audit(db, operator, org, action, key):
    append_operator_audit_in_session(db, actor_subject=operator.subject, action=f"tryout_{action}:{key}",
                                     target_tenant_id=org.id, outcome="success")


def _replace_open_run(db, operator, org, run_id):
    org.open_entry_run_id = run_id
    org.updated_at = datetime.now(timezone.utc)
    for action in ("organization_entry_read", "organization_entry_replace"):
        append_operator_audit_in_session(db, actor_subject=operator.subject, action=action,
                                         outcome="success", target_tenant_id=org.id)


def remove_tryout(operator, key, *, dry_run):
    org = _organization()
    with operator_target(operator, org.id), shared_portal_session(org.id, write=True) as db:
        org = db.scalar(select(OrganizationModel).where(OrganizationModel.id == org.id).with_for_update(read=dry_run))
        match = (ScenarioAssignmentModel.run_id == org.open_entry_run_id if key == "recovery-day"
                 else ScenarioAssignmentModel.tryout_key == key)
        row = db.scalar(_active(org.id).where(match))
        if row is None:
            raise HTTPException(404, "Tryout entry is not configured")
        refuse_retired_protocol(_family(db, row).flow_config.scoring_protocol)
        result = _view(db, org, row, key=key, dry_run=dry_run)
        if not dry_run:
            if key == "recovery-day":
                _replace_open_run(db, operator, org, None)
            else:
                row.tryout_key = None
                _audit(db, operator, org, "remove", key)
        return result


def set_tryout(operator, scenario_id, feedback, *, dry_run, key="recovery-day"):
    org = _organization()
    with operator_target(operator, org.id), shared_portal_session(org.id, write=True) as db:
        org = db.scalar(select(OrganizationModel).where(OrganizationModel.id == org.id).with_for_update(read=dry_run))
        assignment = db.scalar(_active(org.id).where(ScenarioAssignmentModel.scenario_id == str(scenario_id)))
        if assignment is not None:
            run = db.get(AssessmentRunModel, assignment.run_id)
            policy = AssessmentRunPolicy.model_validate(run.policy)
            if assignment.mode != 'follow_latest' or policy.condition_assignment != 'fixed' or policy.feedback_condition != feedback:
                raise HTTPException(409, 'Existing assignment must use follow_latest and the requested fixed feedback arm')
            # The same family check as a new assignment, before the entry and audit writes.
            require_launchable_family(_family(db, assignment))
        else:
            removed_id = db.scalar(select(ScenarioAssignmentModel.id).where(ScenarioAssignmentModel.tenant_id == org.id,
                ScenarioAssignmentModel.scenario_id == str(scenario_id), ScenarioAssignmentModel.removed_at.is_not(None))
                .order_by(ScenarioAssignmentModel.removed_at.desc(), ScenarioAssignmentModel.id.desc()).limit(1))
            assignment_key = f'tryout:{scenario_id}:{feedback}:{removed_id or "first"}'
            assignment = assign_scenario(operator, org.id, scenario_id, assignment_key,
                ('fixed', feedback), mode='follow_latest', dry_run=dry_run, db=db)
        if key != "recovery-day":
            if assignment.scenario_slug != key or (assignment.run_id and assignment.run_id == org.open_entry_run_id):
                raise HTTPException(409, "Practice key must match a separate scenario")
            if not dry_run:
                # assign_scenario returns a DTO on first assignment.
                row = db.scalar(_active(org.id).where(ScenarioAssignmentModel.scenario_id == str(scenario_id)))
                row.tryout_key = key
                _audit(db, operator, org, "set", key)
        elif assignment.scenario_slug in PRACTICE_KEYS:
            raise HTTPException(409, "Practice scenario requires its own key")
        elif not dry_run:
            # Update only this entry in the assignment transaction; preserve the other entry fields.
            _replace_open_run(db, operator, org, assignment.run_id)
        return _view(db, org, assignment, key=key, dry_run=dry_run, feedback=feedback)
