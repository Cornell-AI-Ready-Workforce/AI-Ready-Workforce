"""Give the scale gate a real portal membership and one linked attempt group."""
from uuid import uuid4


def prepare_dashboard(tenant_id: str, session_id: str) -> dict[str, str]:
    from sqlalchemy import select

    from app.core.principal_context import PrincipalContext, with_principal
    from app.core.security import issue_access_token
    from app.db.router import get_session_for_current_tenant
    from app.models.assessments import (
        AssessmentParticipantModel, EmployeeLinkModel, EmployeeUploadBatchModel, ScenarioAssignmentModel,
    )
    from app.models.identity import MembershipModel

    # The study seed has no employee links. Link the measured arrival so the
    # dashboard reaches session, entry and serving-score reads at both scales.
    user = "scale-owner"
    batch_id = str(uuid4())
    with with_principal(PrincipalContext(tenant_id, user, "staff", ("admin",))):
        with get_session_for_current_tenant() as db, db.begin():
            participant = db.execute(select(AssessmentParticipantModel).where(
                AssessmentParticipantModel.organization_id == tenant_id,
                AssessmentParticipantModel.session_id == session_id,
            )).scalar_one()
            assignment = db.execute(select(ScenarioAssignmentModel).where(
                ScenarioAssignmentModel.tenant_id == tenant_id,
                ScenarioAssignmentModel.run_id == participant.run_id,
            )).scalar_one()
            db.add(MembershipModel(
                id=str(uuid4()), user_id=user, organization_id=tenant_id, role="org_staff",
            ))
            db.add(EmployeeUploadBatchModel(
                id=batch_id, tenant_id=tenant_id, assignment_id=assignment.id,
                scenario_id=assignment.scenario_id, scenario_name=assignment.scenario_name,
                run_id=assignment.run_id, file_name="scale.csv", uploaded_by=user,
                links_issued=1, skipped_duplicate_count=0, skipped_other_domain_count=0,
                idempotency_key=batch_id, request_hash=batch_id,
            ))
            db.flush()
            db.add(EmployeeLinkModel(
                participant_id=participant.id, tenant_id=tenant_id, batch_id=batch_id,
                email=f"{batch_id}@example.test", row_number=1,
            ))
        token = issue_access_token(role="org_staff", user_id=user, tenant_id=tenant_id, org_slug=tenant_id)
    return {"Authorization": "Bearer " + token.access_token}
