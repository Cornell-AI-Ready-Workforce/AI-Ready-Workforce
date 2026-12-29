from uuid import uuid4

from app.core.principal_context import PrincipalContext, with_principal
from app.db.session import SessionLocal
from app.models.assessments import ScenarioAssignmentModel
from app.repositories.runtime import case_repository
from app.schemas.contracts import AssessmentRunPolicy
from app.services.assessment_runs_lifecycle import create_assessment_run
from helpers import create_candidate_workspace_family
from test_ws23_employee_links import upload_employees


def invite_pair(client, operator_headers, org):
    tenant = org["organization_id"]
    principal = PrincipalContext(tenant_id=tenant, user_id="fixture", actor_type="staff", roles=("admin",))
    with with_principal(principal):
        family = create_candidate_workspace_family(tenant_id=tenant)
        case_repository.save_task_family(family.model_copy(update={
            "governance_policy": {**family.governance_policy, "duration_minutes": 45},
        }))
        run = create_assessment_run(
            tenant_id=tenant, title="Employee reset", status_value="active", created_by="fixture",
            task_family_id=family.id, attempt_keys=None, policy=AssessmentRunPolicy(condition_assignment="fixed"),
        )
        scenario = str(uuid4())
        with SessionLocal.begin() as db:
            db.add(ScenarioAssignmentModel(
                id=str(uuid4()), tenant_id=tenant, scenario_id=scenario, scenario_slug="reset", scenario_name="Reset",
                source_version=1, task_family_id=str(family.id), run_id=str(run.id), task_count=1,
                assigned_by="fixture", idempotency_key="assignment",
            ))
    response = upload_employees(client, operator_headers, org, scenario, b"private@acme.example\nother@acme.example\n")
    assert response.status_code == 201, response.text
    return response.json()
