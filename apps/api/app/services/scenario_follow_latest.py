"""Advance active shared-tier runs inside the library push transaction."""
from fastapi import HTTPException
from sqlalchemy import select

from app.models.assessments import AssessmentRunModel, ScenarioAssignmentModel
from app.models.organizations import OrganizationModel, TenantConfigModel
from app.repositories.family_content import FamilyContent
from app.repositories.store import store
from app.schemas.audit import AuditLog
from app.schemas.contracts import AssessmentRunPolicy
from app.schemas.scenario_bundles import ScenarioFollowLatestChange, ScenarioFollowLatestSkipped
from app.services.assessment_launch_insert import require_launchable_family
from app.services.assessment_runs_assignment import run_arm_refusal
from app.services.scenario_copies import _copy_content, record_copy
from app.services.scenario_locks import _scope_transaction_to_tenant


def check_run(family, run, slug):
    if [attempt.key for attempt in family.flow_config.attempts] != run.attempt_keys:
        raise HTTPException(409, {'error_code': 'follow_latest_attempts_changed',
            'detail': f'Attempt keys changed for organization {slug}, run {run.id}; pin the assignment or create a new one.'})
    require_launchable_family(family)
    policy = AssessmentRunPolicy.model_validate(run.policy)
    refusal = run_arm_refusal(len(run.attempt_keys), policy.condition_assignment,
                             policy.feedback_condition if policy.condition_assignment == 'fixed' else None)
    if refusal:
        raise HTTPException(409, refusal)


def sync_follow_latest(db, built, *, library_id, actor, dry_run):
    content = FamilyContent(built.family, built.case, built.packs, {built.rubric.id: built.rubric_payload})
    changes, skipped = [], []
    orgs = db.execute(select(OrganizationModel.id, OrganizationModel.slug).where(
        OrganizationModel.is_scenario_library.is_(False)).order_by(OrganizationModel.id)).all()
    for tenant_id, slug in orgs:
        _scope_transaction_to_tenant(db, tenant_id)
        tier = db.scalar(select(TenantConfigModel.isolation_tier).where(
            TenantConfigModel.tenant_id == tenant_id).with_for_update(read=True))
        query = select(ScenarioAssignmentModel).where(ScenarioAssignmentModel.tenant_id == tenant_id,
            ScenarioAssignmentModel.scenario_id == str(built.family.id), ScenarioAssignmentModel.mode == 'follow_latest',
            ScenarioAssignmentModel.removed_at.is_(None)).order_by(ScenarioAssignmentModel.id)
        if tier != 'shared':
            skipped.extend(ScenarioFollowLatestSkipped(organization_id=tenant_id, organization_slug=slug,
                assignment_id=row.id, run_id=row.run_id, from_version=row.source_version,
                to_version=built.family.version, isolation_tier=tier) for row in db.scalars(query))
            continue
        # Upload holds the run, then takes assignment KEY SHARE through its batch FK.
        assignments = db.scalars(query.with_for_update(key_share=True)).all()
        for assignment in assignments:
            run = db.scalar(select(AssessmentRunModel).where(AssessmentRunModel.organization_id == tenant_id,
                AssessmentRunModel.id == assignment.run_id).with_for_update())
            check_run(built.family, run, slug)
            change = ScenarioFollowLatestChange(organization_id=tenant_id, organization_slug=slug,
                assignment_id=assignment.id, run_id=run.id, from_version=assignment.source_version,
                to_version=built.family.version)
            changes.append(change)
            if dry_run:
                continue
            local_id = str(_copy_content(db, content, tenant_id))
            run.task_family_id = assignment.task_family_id = local_id
            assignment.source_version = built.family.version
            # A run title that differs from the saved name was chosen on purpose, so it stays.
            if run.title == assignment.scenario_name:
                run.title = built.case.title
            assignment.scenario_name = built.case.title
            minutes = built.family.governance_policy.get('duration_minutes')
            assignment.total_minutes = minutes * len(run.attempt_keys) if minutes is not None else None
            db.flush()
            record_copy(db, assignment, created_by=actor)
            store.audit_logs.append_in_session(db, AuditLog(tenant_id=tenant_id, actor_role='operator',
                action='scenario_follow_latest_sync', resource_type='scenario_assignment', resource_id=assignment.id,
                metadata={'scenario_id': str(built.family.id), 'task_family_id': local_id, 'run_id': run.id,
                          'from_version': change.from_version, 'to_version': change.to_version}).model_dump(mode='json'))
    # On failure the caller rolls back, which discards these transaction-local GUCs.
    _scope_transaction_to_tenant(db, library_id)
    return changes, skipped
