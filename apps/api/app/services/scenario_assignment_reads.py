"""Tenant-scoped scenario assignment reads."""
from sqlalchemy import func, select

from app.models.assessments import AssessmentRunModel, EmployeeUploadBatchModel, ScenarioAssignmentModel
from app.schemas.contracts import AssessmentRunPolicy
from app.schemas.scenarios import AssignedScenario, AssignedScenarioListResponse


def link_totals(tenant_id, scenario_ids=None):
    batch = EmployeeUploadBatchModel
    query = select(batch.scenario_id, func.sum(batch.links_issued).label("links")).where(batch.tenant_id == tenant_id)
    if scenario_ids is not None:
        query = query.where(batch.scenario_id.in_(scenario_ids))
    return query.group_by(batch.scenario_id)


def _policy_arm(raw):
    policy = AssessmentRunPolicy.model_validate(raw or {})
    return policy.condition_assignment, policy.feedback_condition if policy.condition_assignment == "fixed" else None


def _arm(db, run_id):
    return _policy_arm(db.get(AssessmentRunModel, run_id).policy)


def _assigned(assignment, links, arm):
    result = AssignedScenario.model_validate(assignment)
    result.links_issued = links
    result.condition_assignment, result.feedback_condition = arm
    return result


def assigned_dto(db, assignment):
    total = db.execute(link_totals(assignment.tenant_id, [assignment.scenario_id])).one_or_none()
    return _assigned(assignment, total.links if total else 0, _arm(db, assignment.run_id))


def list_assignments(db, tenant_id):
    assignment = ScenarioAssignmentModel
    run = AssessmentRunModel
    totals = link_totals(tenant_id).subquery()
    rows = db.execute(select(assignment, run.policy, func.coalesce(totals.c.links, 0))
        .join(run, (run.id == assignment.run_id) & (run.organization_id == assignment.tenant_id))
        .outerjoin(totals, totals.c.scenario_id == assignment.scenario_id)
        .where(assignment.tenant_id == tenant_id, assignment.removed_at.is_(None))
        .order_by(assignment.assigned_at, assignment.id))
    return AssignedScenarioListResponse(items=[_assigned(row, links, _policy_arm(policy)) for row, policy, links in rows])
