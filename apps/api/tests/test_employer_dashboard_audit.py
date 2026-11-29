"""Employer-dashboard audit probes (assessment completion tracking).

The first two tests pin /cohorts progress for unfinished participants; the third pins which
participants the WS23 org dashboard counts.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from helpers import create_frozen_session, create_two_attempt_candidate_workspace_family, persist_scored_result, steps_score
from test_ws23_dashboard import seed_dashboard_attempt
from test_ws23_employee_links import employee_assignment as employee_assignment, upload_employees
from test_ws23_scenarios import scenario_library as scenario_library


def test_cohort_row_does_not_count_an_unlaunched_participant_as_scored(client, admin_headers) -> None:
    seeded = create_frozen_session()
    run = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Cohort progress audit",
            "task_family_id": str(seeded.task_family_id),
            "policy": {"condition_assignment": "fixed", "feedback_condition": "ai_feedback"},
        },
    )
    assert run.status_code == 201, run.text
    participant = client.post(
        f"/v1/assessment-runs/{run.json()['id']}/participants",
        headers=admin_headers,
        json={"participant_label": "Unlaunched", "participant_email": "unlaunched@example.test"},
    )
    assert participant.status_code == 201, participant.text

    cohorts = client.get("/v1/employer/cohorts", headers=admin_headers)
    assert cohorts.status_code == 200, cohorts.text
    row = next(item for item in cohorts.json()["cohorts"] if item["id"] == run.json()["id"])
    assert row["candidates"] == 1
    assert row["scored"] == 0
    assert row["stage"] == "scoring"


def test_cohort_row_does_not_count_a_baseline_only_two_task_participant_as_scored(client, admin_headers) -> None:
    from sqlalchemy import update
    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentParticipantModel
    from app.schemas.contracts import Interpretation, Report

    family = create_two_attempt_candidate_workspace_family()
    run = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Two-task cohort progress audit",
            "task_family_id": str(family.id),
            "policy": {"condition_assignment": "fixed", "feedback_condition": "ai_feedback"},
        },
    )
    assert run.status_code == 201, run.text
    assert len(run.json()["attempt_keys"]) == 2
    participant = client.post(
        f"/v1/assessment-runs/{run.json()['id']}/participants",
        headers=admin_headers,
        json={"participant_label": "Baseline only", "participant_email": "baseline@example.test"},
    )
    assert participant.status_code == 201, participant.text
    # Attempt 1 is scored; the attempt-2 row does not exist yet.
    session = create_frozen_session(status="scored")
    score = steps_score(session.id)
    persist_scored_result(
        session.id, score,
        report=Report(session_id=session.id, score_result=score, interpretation=Interpretation(summary="fixture")),
    )
    with SessionLocal.begin() as db:
        db.execute(
            update(AssessmentParticipantModel)
            .where(AssessmentParticipantModel.id == participant.json()["id"])
            .values(session_id=str(session.id))
        )

    cohorts = client.get("/v1/employer/cohorts", headers=admin_headers)
    assert cohorts.status_code == 200, cohorts.text
    row = next(item for item in cohorts.json()["cohorts"] if item["id"] == run.json()["id"])
    assert row["candidates"] == 1
    assert row["scored"] == 0
    assert row["stage"] == "scoring"


def test_org_dashboard_counts_only_employee_link_participants(client, operator_headers, employee_assignment) -> None:
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentParticipantModel

    org, assignment = employee_assignment
    tenant_id = org["organization_id"]
    now = datetime.now(timezone.utc)
    assert upload_employees(client, operator_headers, org, assignment["scenario_id"]).status_code == 201
    with SessionLocal.begin() as db:
        linked = db.scalars(
            select(AssessmentParticipantModel).where(AssessmentParticipantModel.run_id == assignment["run_id"])
        ).one()
        fields = {
            column.key: getattr(linked, AssessmentParticipantModel.__mapper__.get_property_by_column(column).key)
            for column in AssessmentParticipantModel.__mapper__.columns
        }
        fields.pop("tenant_id")
        # Same run and scenario, but added without an employee link (study, tryout, or manual add).
        unlinked = AssessmentParticipantModel(**{
            **fields, "id": str(uuid4()), "organization_id": tenant_id, "session_id": None,
            "participant_email": "manual@acme.example", "launch_token_hash": uuid4().hex * 2,
        })
        db.add(unlinked)
        db.flush()
        for row in (linked, unlinked):
            seed_dashboard_attempt(db, row, entered=now - timedelta(minutes=30), completed=now - timedelta(minutes=10))

    report = client.get(
        f"/v1/operator/organizations/{tenant_id}/portal-view/dashboard?group=all", headers=operator_headers
    )
    assert report.status_code == 200, report.text
    assert report.json()["totals"]["invited"] == 1
    assert report.json()["hero_completed"] == 1
