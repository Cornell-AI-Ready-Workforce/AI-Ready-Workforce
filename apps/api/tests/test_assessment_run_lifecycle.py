from __future__ import annotations

from helpers import create_frozen_session


def _create_run(client, admin_headers) -> dict:
    seeded = create_frozen_session()
    response = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Assessment lifecycle test",
            "task_family_id": str(seeded.task_family_id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _add_participant(client, admin_headers, run_id: str) -> dict:
    response = client.post(
        f"/v1/assessment-runs/{run_id}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Lifecycle Candidate",
            "participant_email": "lifecycle@example.test",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _token(participant: dict) -> str:
    return participant["start_url"].split("token=", 1)[1]


def test_closed_run_blocks_participants_and_launch(client, admin_headers) -> None:
    run = _create_run(client, admin_headers)
    participant = _add_participant(client, admin_headers, run["id"])

    closed = client.patch(
        f"/v1/assessment-runs/{run['id']}",
        headers=admin_headers,
        json={"status": "closed"},
    )
    assert closed.status_code == 200
    assert closed.json()["status"] == "closed"

    add_after_close = client.post(
        f"/v1/assessment-runs/{run['id']}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Blocked Candidate",
            "participant_email": "blocked@example.test",
        },
    )
    assert add_after_close.status_code == 409
    assert client.post(
        "/v1/assessment-launch",
        json={"token": _token(participant)},
    ).status_code == 409


def test_revoked_participant_token_cannot_launch(client, admin_headers) -> None:
    run = _create_run(client, admin_headers)
    participant = _add_participant(client, admin_headers, run["id"])

    revoked = client.post(
        f"/v1/assessment-runs/{run['id']}/participants/"
        f"{participant['id']}/revoke",
        headers=admin_headers,
        json={"reason": "Candidate withdrew."},
    )
    assert revoked.status_code == 200
    assert revoked.json()["status"] == "revoked"
    assert client.post(
        "/v1/assessment-launch",
        json={"token": _token(participant)},
    ).status_code == 404


def test_employee_link_checks_org_host_before_creating_or_resuming_session(client, admin_headers):
    from sqlalchemy import select

    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentParticipantModel
    from app.models.organizations import OrganizationModel
    from app.models.sessions import SessionModel

    run = _create_run(client, admin_headers)
    participant = _add_participant(client, admin_headers, run["id"])
    with SessionLocal.begin() as db:
        row = db.get(AssessmentParticipantModel, participant["id"])
        row.launch_metadata = {**row.launch_metadata, "employee_link": True}
        slug = db.get(OrganizationModel, row.organization_id).slug
        initial_sessions = set(db.scalars(select(SessionModel.id)))
    for host in (None, "wrong-org"):
        response = client.post(
            "/v1/assessment-launch", json={"token": _token(participant)},
            headers={"x-aiw-org-slug": host} if host else {},
        )
        assert response.status_code == 404, response.text
    with SessionLocal() as db:
        assert db.get(AssessmentParticipantModel, participant["id"]).session_id is None
        assert set(db.scalars(select(SessionModel.id))) == initial_sessions
    launch = client.post(
        "/v1/assessment-launch", json={"token": _token(participant)}, headers={"x-aiw-org-slug": slug},
    )
    assert launch.status_code == 201, launch.text
    assert client.post(
        "/v1/assessment-launch", json={"token": _token(participant)}, headers={"x-aiw-org-slug": "wrong-org"},
    ).status_code == 404
    resumed = client.post(
        "/v1/assessment-launch", json={"token": _token(participant)}, headers={"x-aiw-org-slug": slug},
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["session_id"] == launch.json()["session_id"]


def test_dashboard_with_41_participants_filters_the_run_in_sql(client, admin_headers):
    from sqlalchemy import event

    from app.db.session import engine

    run = _create_run(client, admin_headers)
    other_run = _create_run(client, admin_headers)
    for index in range(41):
        response = client.post(
            f"/v1/assessment-runs/{run['id']}/participants",
            headers=admin_headers,
            json={"participant_label": f"Synthetic {index}", "participant_email": f"p{index}@example.test"},
        )
        assert response.status_code == 201, response.text
    _add_participant(client, admin_headers, other_run["id"])
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") and "FROM assessment_participants" in statement:
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        response = client.get(f"/v1/assessment-runs/{run['id']}", headers=admin_headers)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert response.status_code == 200, response.text
    assert len(response.json()["participants"]) == 41
    assert statements
    assert all("WHERE" in statement and "assessment_participants.run_id =" in statement for statement in statements)
