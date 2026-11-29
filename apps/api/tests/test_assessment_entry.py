import csv
import io

from app.core.security import issue_access_token
from helpers import create_frozen_session


def _candidate_headers(candidate_id: str) -> dict[str, str]:
    token = issue_access_token(
        role="candidate",
        user_id=candidate_id,
        tenant_id="tenant_a",
    ).access_token
    return {"Authorization": f"Bearer {token}"}


def _create_run(client, admin_headers, *, title: str) -> dict:
    seeded = create_frozen_session()
    response = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": title,
            "task_family_id": str(seeded.task_family_id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _add_participant(
    client,
    admin_headers,
    run_id: str,
    *,
    email: str,
) -> dict:
    response = client.post(
        f"/v1/assessment-runs/{run_id}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Role Context Candidate",
            "participant_email": email,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _launch_assessment_session(client, admin_headers, *, email: str = "role-context@example.test") -> tuple[dict, dict[str, str]]:
    run = _create_run(
        client,
        admin_headers,
        title=f"Role context assessment {email}",
    )
    participant = _add_participant(client, admin_headers, run["id"], email=email)
    token = participant["start_url"].split("token=", 1)[1]
    launch = client.post("/v1/assessment-launch", json={"token": token})
    assert launch.status_code == 201
    launch_payload = launch.json()
    return launch_payload, _candidate_headers(launch_payload["candidate_id"])


def test_assessment_starts_with_plain_preflight_events(client, admin_headers):
    launch, headers = _launch_assessment_session(client, admin_headers)
    session_id = launch["session_id"]
    response = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=headers,
        json={"events": [
            {"event_type": "candidate_preflight_acknowledged", "payload": {}},
            {"event_type": "preflight_completed", "payload": {}},
        ]},
    )
    assert response.status_code == 202, response.text
    session = client.get(f"/v1/sessions/{session_id}", headers=headers)
    assert session.status_code == 200
    assert session.json()["policy"]["preflight_acknowledged"] is True
    assert "role_context" not in session.json()["policy"]
    export = client.get(
        f"/v1/assessment-runs/{launch['run_id']}/export.csv", headers=admin_headers,
    )
    assert export.status_code == 200
    row = next(csv.DictReader(io.StringIO(export.text)))
    for field in ("role", "unit", "domain_familiarity", "ai_use_frequency", "task_familiarity"):
        assert row[field] == ""


def test_assessment_rejects_non_preflight_events_until_acknowledged(client, admin_headers):
    launch, headers = _launch_assessment_session(client, admin_headers)
    events_url = f"/v1/sessions/{launch['session_id']}/events"
    # This is the only candidate ingress event outside the preflight bootstrap set.
    event = {"event_type": "cowork_tour_terminated", "payload": {"reason": "completed"}}

    blocked = client.post(events_url, headers=headers, json={"events": [event]})
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"] == "assessment preflight acknowledgement required"

    acknowledged = client.post(
        events_url,
        headers=headers,
        json={"events": [
            {"event_type": "candidate_preflight_acknowledged", "payload": {}},
            {"event_type": "preflight_completed", "payload": {}},
        ]},
    )
    assert acknowledged.status_code == 202, acknowledged.text

    accepted = client.post(events_url, headers=headers, json={"events": [event]})
    assert accepted.status_code == 202, accepted.text
    assert accepted.json()["accepted"] == 1
