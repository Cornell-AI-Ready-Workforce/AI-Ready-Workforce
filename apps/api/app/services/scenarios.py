"""Operator catalog and atomic, frozen tenant copies of published families."""
from contextlib import nullcontext
from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.principal_context import PrincipalContext, with_principal
from app.db.router import get_session_for_current_tenant
from app.db.session import SessionLocal
from app.models.organizations import (
    OrganizationModel,
    TenantConfigModel,
)
from app.models.instruments import (
    TaskFamilyModel,
)
from app.models.assessments import (
    ScenarioRegistrationModel,
    ScenarioAssignmentModel,
    EmployeeUploadBatchModel,
    AssessmentRunModel,
)
from app.repositories.family_content import load_family_content
from app.schemas.audit import AuditLog
from app.services.assessment_launch_insert import require_launchable_family
from app.schemas.contracts import AssessmentRunPolicy
from app.schemas.scenarios import (AssignedScenario, AssignedScenarioListResponse, ScenarioRead,
    ScenarioTask, ScenarioOrganization, ScenarioListResponse)
from app.services.org_portal import operator_target, registered_organization, shared_portal_session
from app.db.platform_operator_audit import append_operator_audit_in_session
from app.repositories.store import store
from app.services.assessment_runs_assignment import run_arm_refusal
from app.services.scenario_copies import _copy_content, _require_publication, record_copy
from app.services.scenario_locks import lock_library_family as _lock_library_family


def library_organization(db):
    org = db.scalar(select(OrganizationModel).where(OrganizationModel.is_scenario_library.is_(True)))
    if org is None:
        raise HTTPException(409, {'error_code': 'scenario_library_unconfigured',
            'detail': 'Scenario library is not configured. Run make create-scenario-library first.'})
    return org


def create_library(operator):
    # An operator-only script endpoint; uniqueness is also enforced by PostgreSQL.
    try:
        with SessionLocal.begin() as db:
            existing = db.scalar(select(OrganizationModel).where(OrganizationModel.is_scenario_library.is_(True)))
            if existing:
                return {'organization_id': existing.id, 'slug': existing.slug}
            org = OrganizationModel(id=f'org_{uuid4()}', slug='scenario-library', name='Scenario library',
                                    kind='internal', is_scenario_library=True)
            db.add(org)
            db.flush()
            with with_principal(PrincipalContext(tenant_id=org.id, user_id=operator.subject, actor_type='operator')):
                # The transaction began before this newly-created tenant existed.
                if db.bind.dialect.name == 'postgresql':
                    from sqlalchemy import text
                    db.execute(text("SELECT set_config('app.current_tenant_id', :id, true)"), {'id': org.id})
                db.add(TenantConfigModel(tenant_id=org.id, status='active', isolation_tier='shared',
                    portal_features=['cases','generator','assessments']))
                db.flush()
            append_operator_audit_in_session(db, actor_subject=operator.subject, action='scenario_library_create', outcome='success', target_tenant_id=org.id)
            return {'organization_id': org.id, 'slug': org.slug}
    except IntegrityError:
        raise HTTPException(409, 'Scenario library or reserved slug already exists') from None


def register_scenario(scenario_id, payload, operator):
    with SessionLocal() as db:
        library_id = library_organization(db).id
        if payload.organization_id:
            org = registered_organization(db, payload.organization_id)
            if org.is_scenario_library:
                raise HTTPException(409, {'error_code': 'scenario_unavailable', 'detail': 'Scenario is unavailable to this organization.'})
    try:
        with operator_target(operator, library_id), shared_portal_session(library_id, write=True) as db:
            family = db.get(TaskFamilyModel, str(scenario_id))
            if family is None or family.tenant_id != library_id:
                raise HTTPException(404, 'Scenario not found')
            row = db.get(ScenarioRegistrationModel, str(scenario_id))
            if row is None:
                row = ScenarioRegistrationModel(id=str(scenario_id), library_tenant_id=library_id)
                db.add(row)
            row.slug, row.availability, row.organization_id = payload.slug, payload.availability, payload.organization_id
            db.flush()
            append_operator_audit_in_session(db, actor_subject=operator.subject, action='scenario_register', outcome='success', target_tenant_id=library_id)
    except IntegrityError:
        raise HTTPException(409, {'error_code': 'scenario_slug_taken', 'detail': 'Scenario slug already registered.'}) from None
    return read_scenario(operator, str(scenario_id))


def _status(family):
    if family.status != 'published':
        return 'draft'
    return 'retired' if family.template_lifecycle_status == 'archived' else 'published'


def _scenario(content, registration):
    family = content.family
    minutes = family.governance_policy.get('duration_minutes')
    tasks = []
    two_tasks = len(family.flow_config.attempts) == 2
    for attempt in family.flow_config.attempts:
        rubric = content.rubrics.get(attempt.rubric_id or family.rubric_id, {})
        dimensions = [item['key'] for item in rubric.get('dimensions', [])]
        # steps_v1 has no Adaptive Flexibility score.
        label_only = family.flow_config.scoring_protocol == 'steps_v1'
        tasks.append(ScenarioTask(key=attempt.key, name=attempt.company or attempt.key,
            time_limit_minutes=minutes, dimensions=[key for key in dimensions if key != 'adaptive_flexibility' or (two_tasks and not label_only)],
            label_only_dimensions=['adaptive_flexibility'] if label_only and two_tasks else []))
    return ScenarioRead(id=str(family.id), slug=registration.slug if registration else None,
        name=content.case.title, status=_status(family),
        availability=registration.availability if registration else None,
        organization_id=registration.organization_id if registration else None, registered=registration is not None,
        task_count=len(tasks), time_limits_minutes=[minutes for _ in tasks],
        total_minutes=minutes * len(tasks) if minutes is not None else None, tasks=tasks, organizations=[])


def list_scenarios(operator, *, organization_id=None):
    with SessionLocal() as db:
        library_id = library_organization(db).id
        orgs = [(o.id, o.name, o.slug) for o in db.scalars(select(OrganizationModel).where(OrganizationModel.is_scenario_library.is_(False)))]
        if organization_id is not None and organization_id not in {o[0] for o in orgs}:
            raise HTTPException(404, 'Organization not found')
        registrations = {r.id: r for r in db.scalars(select(ScenarioRegistrationModel))}
    with operator_target(operator, library_id), get_session_for_current_tenant() as db:
        db.connection(execution_options={'isolation_level': 'REPEATABLE READ'})
        items = []
        for family_id in db.scalars(select(TaskFamilyModel.id).where(TaskFamilyModel.tenant_id == library_id).order_by(TaskFamilyModel.id)):
            registration = registrations.get(family_id)
            if organization_id and (registration is None or (registration.availability == 'restricted' and registration.organization_id != organization_id)):
                continue
            content = load_family_content(store, db, UUID(family_id), tenant_id=library_id)
            item = _scenario(content, registration)
            # A retired scenario leaves every organization's Add scenario options.
            if organization_id and item.status == 'retired':
                continue
            if item.organization_id:
                _, item.organization_name, item.organization_slug = next(org for org in orgs if org[0] == item.organization_id)
            items.append(item)
    by_id = {item.id: item for item in items}
    for org_id, name, slug in orgs:
        if organization_id and org_id != organization_id:
            continue
        with operator_target(operator, org_id), get_session_for_current_tenant() as db:
            seen = set()
            for assignment in db.scalars(select(ScenarioAssignmentModel).where(ScenarioAssignmentModel.tenant_id == org_id)):
                item = by_id.get(assignment.scenario_id)
                if item:
                    count = db.scalar(select(func.coalesce(func.sum(EmployeeUploadBatchModel.links_issued), 0)).where(EmployeeUploadBatchModel.tenant_id == org_id, EmployeeUploadBatchModel.scenario_id == item.id))
                    if assignment.scenario_id not in seen and (assignment.removed_at is None or count):
                        item.organizations.append(ScenarioOrganization(organization_id=org_id, name=name, slug=slug, links_issued=count))
                        seen.add(assignment.scenario_id)
                    if organization_id and assignment.removed_at is None:
                        item.already_assigned = True
    return ScenarioListResponse(items=items)


def read_scenario(operator, scenario_id):
    item = next((s for s in list_scenarios(operator).items if s.id == scenario_id), None)
    if item is None:
        raise HTTPException(404, 'Scenario not found')
    return item


def _arm(db, run_id):
    policy = AssessmentRunPolicy.model_validate(db.get(AssessmentRunModel, run_id).policy or {})
    fixed = policy.condition_assignment == 'fixed'
    return policy.condition_assignment, policy.feedback_condition if fixed else None


def assigned_dto(db, assignment):
    result = AssignedScenario.model_validate(assignment)
    result.links_issued = db.scalar(select(func.coalesce(func.sum(EmployeeUploadBatchModel.links_issued), 0)).where(
        EmployeeUploadBatchModel.tenant_id == assignment.tenant_id, EmployeeUploadBatchModel.scenario_id == assignment.scenario_id))
    result.condition_assignment, result.feedback_condition = _arm(db, assignment.run_id)
    return result


def list_assignments(db, tenant_id):
    rows = db.scalars(select(ScenarioAssignmentModel).where(ScenarioAssignmentModel.tenant_id == tenant_id,
        ScenarioAssignmentModel.removed_at.is_(None)).order_by(ScenarioAssignmentModel.assigned_at, ScenarioAssignmentModel.id))
    return AssignedScenarioListResponse(items=[assigned_dto(db, row) for row in rows])


def assign_scenario(operator, tenant_id, scenario_id, idempotency_key, arm, *, mode='pinned', dry_run=False, db=None):
    from app.services.assessment_runs_lifecycle import create_assessment_run
    from app.schemas.scenarios import ScenarioAssignmentPlan

    with SessionLocal() as registry:
        library_id = library_organization(registry).id
        if registered_organization(registry, tenant_id).is_scenario_library:
            raise HTTPException(409, {'error_code': 'scenario_unavailable', 'detail': 'Scenario is unavailable to this organization.'})
    # Read one consistent library snapshot of the family, case, packs and rubrics.
    # This closes before customer writes; Tryout may already hold the customer lock.
    with operator_target(operator, library_id), get_session_for_current_tenant() as source_db:
        source_db.connection(execution_options={'isolation_level': 'REPEATABLE READ'})
        content = load_family_content(store, source_db, UUID(str(scenario_id)), tenant_id=library_id)
    # The customer transaction also takes the library family row lock; see _lock_library_family.
    target = nullcontext(db) if db is not None else shared_portal_session(tenant_id, write=True)
    with operator_target(operator, tenant_id), target as db:
        # Same lock as uploads/removal; retries and concurrent requests cannot mint extra runs.
        db.scalar(select(OrganizationModel).where(OrganizationModel.id == tenant_id).with_for_update(read=dry_run))
        prior = db.scalar(select(ScenarioAssignmentModel).where(ScenarioAssignmentModel.tenant_id == tenant_id, ScenarioAssignmentModel.idempotency_key == idempotency_key))
        if prior:
            if prior.scenario_id != str(scenario_id) or _arm(db, prior.run_id) != arm or prior.mode != mode:
                raise HTTPException(409, {'error_code': 'idempotency_key_reused', 'detail': 'Idempotency key was used with different content.'})
            return assigned_dto(db, prior)
        registration = db.scalar(select(ScenarioRegistrationModel).where(ScenarioRegistrationModel.id == str(scenario_id)).with_for_update(read=dry_run))
        if registration is None or (registration.availability == 'restricted' and registration.organization_id != tenant_id):
            raise HTTPException(409, {'error_code': 'scenario_unavailable', 'detail': 'Scenario is unavailable to this organization.'})
        existing = db.scalar(select(ScenarioAssignmentModel).where(ScenarioAssignmentModel.tenant_id == tenant_id,
            ScenarioAssignmentModel.scenario_id == str(scenario_id), ScenarioAssignmentModel.removed_at.is_(None)))
        if existing:
            raise HTTPException(409, {'error_code': 'scenario_already_assigned', 'detail': 'Scenario is already assigned.'})
        # Publication and lifecycle come from the locked row, not the earlier snapshot,
        # so a retire that committed meanwhile is seen and a later one waits.
        family = _lock_library_family(db, library_id, tenant_id, scenario_id, read=dry_run)
        if content is None or family is None or family.status != 'published':
            raise HTTPException(409, {'error_code': 'scenario_draft', 'detail': 'Publish the scenario before assigning it.'})
        if family.template_lifecycle_status == 'archived':
            raise HTTPException(409, {'error_code': 'scenario_retired', 'detail': 'Scenario is retired.'})
        # A push between the snapshot and this lock would copy stale content under the new version.
        if family.version != content.family.version:
            raise HTTPException(409, {'error_code': 'scenario_changed', 'detail': 'Scenario changed during assignment; retry with the same key.'})
        flow = content.family.flow_config
        require_launchable_family(content.family)
        refusal = run_arm_refusal(len(flow.attempts), *arm)
        if refusal:
            raise HTTPException(409, refusal)
        _require_publication(content)
        removed = db.scalar(select(ScenarioAssignmentModel).where(ScenarioAssignmentModel.tenant_id == tenant_id,
            ScenarioAssignmentModel.scenario_id == str(scenario_id), ScenarioAssignmentModel.removed_at.is_not(None))
            .order_by(ScenarioAssignmentModel.removed_at.desc(), ScenarioAssignmentModel.assigned_at.desc()).limit(1))
        if removed and mode == 'pinned' and removed.source_version != content.family.version:
            removed = None
        description = _scenario(content, registration)
        if removed:
            # The reused run keeps the arm its issued links were created with.
            if _arm(db, removed.run_id) != arm:
                raise HTTPException(409, {'error_code': 'scenario_arm_changed', 'detail': 'Scenario was assigned with a different arm.'})
            local_id, run_id = removed.task_family_id, removed.run_id
            if mode == 'follow_latest' and removed.source_version != content.family.version:
                from app.services.scenario_follow_latest import check_run

                run = db.scalar(select(AssessmentRunModel).where(AssessmentRunModel.organization_id == tenant_id,
                    AssessmentRunModel.id == run_id).with_for_update(read=dry_run))
                check_run(content.family, run, registered_organization(db, tenant_id).slug)
            # The copy keeps the flow it was copied with, so it gets the library family's checks.
            local = (content if mode == 'follow_latest' and removed.source_version != content.family.version
                     else load_family_content(store, db, UUID(str(local_id)), tenant_id=tenant_id))
            if local is None:
                raise HTTPException(409, {'error_code': 'scenario_unavailable', 'detail': 'Scenario is unavailable to this organization.'})
            require_launchable_family(local.family)
            _require_publication(local)
        if dry_run:
            return ScenarioAssignmentPlan(scenario_id=str(scenario_id), scenario_slug=registration.slug,
                source_version=content.family.version, run_id=removed.run_id if removed else None, mode=mode)
        if removed:
            if mode == 'follow_latest' and removed.source_version != content.family.version:
                local_id = _copy_content(db, content, tenant_id)
                run.task_family_id = str(local_id)
                db.flush()
        else:
            local_id = _copy_content(db, content, tenant_id)
            run = create_assessment_run(tenant_id=tenant_id, title=description.name, status_value='active',
                created_by=operator.subject, task_family_id=local_id, attempt_keys=None,
                policy=AssessmentRunPolicy(condition_assignment=arm[0], feedback_condition=arm[1] or 'ai_feedback',
                    improvement_bonus=False), db=db)
            run_id = str(run.id)
        assignment = ScenarioAssignmentModel(id=str(uuid4()), tenant_id=tenant_id, scenario_id=str(scenario_id),
            scenario_slug=removed.scenario_slug if removed else registration.slug,
            scenario_name=removed.scenario_name if removed else description.name, source_version=content.family.version,
            mode=mode,
            task_family_id=str(local_id), run_id=run_id, task_count=removed.task_count if removed else description.task_count,
            total_minutes=description.total_minutes if mode == 'follow_latest' or not removed else removed.total_minutes,
            assigned_by=operator.subject, idempotency_key=idempotency_key)
        db.add(assignment)
        db.flush()
        record_copy(db, assignment)
        append_operator_audit_in_session(db, actor_subject=operator.subject, action='scenario_assign', outcome='success', target_tenant_id=tenant_id)
        return assigned_dto(db, assignment)


def retire_scenario(operator, scenario_id):
    """Archive a published library family; tenant copies, runs and issued links are untouched."""
    with SessionLocal() as db:
        library_id = library_organization(db).id
    with operator_target(operator, library_id), shared_portal_session(library_id, write=True) as db:
        content = load_family_content(store, db, UUID(str(scenario_id)), tenant_id=library_id, for_update=True)
        if content is None:
            raise HTTPException(404, 'Scenario not found')
        if content.family.status != 'published':
            raise HTTPException(409, {'error_code': 'scenario_not_published', 'detail': 'Only a published scenario can be retired.'})
        if content.family.template_lifecycle_status != 'archived':
            store.task_families.set_in_session(db, content.family.id, {'template_lifecycle_status': 'archived'})
            store.audit_logs.append_in_session(db, AuditLog(tenant_id=library_id, actor_role='operator', action='update',
                resource_type='task_family_lifecycle', resource_id=str(content.family.id),
                metadata={'template_lifecycle_status': 'archived', 'retired_by': operator.subject}).model_dump(mode='json'))
    return read_scenario(operator, str(scenario_id))


def remove_scenario(operator, tenant_id, scenario_id):
    with operator_target(operator, tenant_id), shared_portal_session(tenant_id, write=True) as db:
        db.scalar(select(OrganizationModel).where(OrganizationModel.id == tenant_id).with_for_update())
        row = db.scalar(select(ScenarioAssignmentModel).where(ScenarioAssignmentModel.tenant_id == tenant_id,
            ScenarioAssignmentModel.scenario_id == str(scenario_id), ScenarioAssignmentModel.removed_at.is_(None)).with_for_update())
        if row is None:
            raise HTTPException(404, {'error_code': 'scenario_assignment_not_found', 'detail': 'Scenario is not assigned.'})
        row.removed_at = datetime.now(timezone.utc)
        append_operator_audit_in_session(db, actor_subject=operator.subject, action='scenario_remove', outcome='success', target_tenant_id=tenant_id)
        return assigned_dto(db, row)
