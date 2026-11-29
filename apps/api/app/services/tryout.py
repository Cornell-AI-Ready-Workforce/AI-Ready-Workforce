"""Resolve and configure the shared organization's platform tryout entry."""
from datetime import datetime, timezone
from uuid import UUID
from fastapi import HTTPException
from sqlalchemy import select
from app.core.config import get_settings
from app.db.session import SessionLocal
from app.db.platform_operator_audit import append_operator_audit_in_session
from app.models.assessments import AssessmentRunModel, ScenarioAssignmentModel
from app.models.organizations import OrganizationModel
from app.repositories.store import store
from app.schemas.score_protocols import refuse_retired_protocol
from app.schemas.task_families import TaskFamily
from app.schemas.contracts import AssessmentRunPolicy
from app.services.org_portal import organization_by_slug, org_entry_target, operator_target, shared_portal_session
from app.services.assessment_launch_insert import require_launchable_family
from app.services.scenarios import assign_scenario
from app.schemas.scenarios import TryoutResponse


def open_entry_target(slug):
    if not slug:
        raise HTTPException(503, 'Open entry organization is not configured: AIW_OPEN_ENTRY_ORG_SLUG must be set')
    try:
        return org_entry_target(slug, 'open')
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


def _view(db, org, assignment, *, dry_run=False, feedback=None):
    run = db.get(AssessmentRunModel, assignment.run_id) if assignment.run_id else None
    policy = AssessmentRunPolicy.model_validate(run.policy) if run else None
    return TryoutResponse(organization_id=org.id, organization_slug=org.slug,
        scenario_id=assignment.scenario_id, scenario_slug=assignment.scenario_slug,
        source_version=assignment.source_version, run_id=run.id if run else None, mode=assignment.mode,
        condition_assignment=policy.condition_assignment if policy else 'fixed',
        feedback_condition=policy.feedback_condition if policy else feedback, dry_run=dry_run)


def show_tryout(operator):
    org = _organization()
    with operator_target(operator, org.id), shared_portal_session(org.id) as db:
        assignment = db.scalar(select(ScenarioAssignmentModel).where(ScenarioAssignmentModel.tenant_id == org.id,
            ScenarioAssignmentModel.run_id == org.open_entry_run_id, ScenarioAssignmentModel.removed_at.is_(None)))
        if assignment is None:
            raise HTTPException(409, 'Tryout entry has no active scenario assignment')
        refuse_retired_protocol(_family(db, assignment).flow_config.scoring_protocol)
        return _view(db, org, assignment)


def set_tryout(operator, scenario_id, feedback, *, dry_run):
    org = _organization()
    with operator_target(operator, org.id), shared_portal_session(org.id, write=True) as db:
        org = db.scalar(select(OrganizationModel).where(OrganizationModel.id == org.id).with_for_update(read=dry_run))
        assignment = db.scalar(select(ScenarioAssignmentModel).where(ScenarioAssignmentModel.tenant_id == org.id,
            ScenarioAssignmentModel.scenario_id == str(scenario_id), ScenarioAssignmentModel.removed_at.is_(None)))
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
        if not dry_run:
            # Update only this entry in the assignment transaction; preserve the other entry fields.
            org.open_entry_run_id = assignment.run_id
            org.updated_at = datetime.now(timezone.utc)
            for action in ('organization_entry_read', 'organization_entry_replace'):
                append_operator_audit_in_session(db, actor_subject=operator.subject, action=action,
                    outcome='success', target_tenant_id=org.id)
        return _view(db, org, assignment, dry_run=dry_run, feedback=feedback)
