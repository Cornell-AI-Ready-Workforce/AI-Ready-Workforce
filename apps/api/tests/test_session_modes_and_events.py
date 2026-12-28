from helpers import FIXTURE_GENERATE, create_validated_case
from helpers import valid_publish_payload
from app.core.security import issue_access_token
from app.events import PRODUCERS, Actor
from app.services.jobs import process_jobs_until_empty
from app.repositories.runtime import session_repository
from bound_family import publish_bound


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _bootstrap_session(client, admin_headers):
    case_res = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Session Mode + Events Case",
            "scenario": "Investigate KPI change and justify escalation.",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["sql_workspace", "dashboard_workspace", "copilot"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace", "dashboard_workspace", "copilot"],
        },
    )
    assert case_res.status_code == 201
    case_id = case_res.json()["id"]

    generate = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "session-mode-events-gen-1"},
        json=FIXTURE_GENERATE,
    )
    assert generate.status_code == 202
    generated = _job_result(client, generate.json()["job_id"], admin_headers)
    task_family_id = generated["task_family"]["id"]

    review = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=admin_headers,
        json={"decision": "approve", "review_note": "ready"},
    )
    assert review.status_code == 200
    publish = publish_bound(
        client, task_family_id,
        headers=admin_headers,
        json=valid_publish_payload(),
    )
    assert publish.status_code == 200

    session_res = client.post(
        "/v1/sessions",
        headers=admin_headers,
        json={"task_family_id": task_family_id, "candidate_id": "candidate_1", "policy": {"raw_content_opt_in": False}},
    )
    assert session_res.status_code == 201
    return session_res.json()["id"]


def test_session_mode_accepts_all_four_modes(client, admin_headers):
    session_id = _bootstrap_session(client, admin_headers)
    modes = [
        "practice",
        "assessment",
        "assessment_no_ai",
        "assessment_ai_assisted",
    ]

    for mode in modes:
        response = client.post(
            f"/v1/sessions/{session_id}/mode",
            headers=admin_headers,
            json={"mode": mode},
        )
        assert response.status_code == 200
        assert response.json()["policy"]["assistant_mode"] == mode

    invalid = client.post(
        f"/v1/sessions/{session_id}/mode",
        headers=admin_headers,
        json={"mode": "invalid_mode"},
    )
    assert invalid.status_code == 422
    payload = invalid.json()
    assert payload["error_code"] == "validation_error"


def test_assessment_no_ai_blocks_assistant_with_explicit_event_and_error(client, admin_headers, candidate_headers):
    session_id = _bootstrap_session(client, admin_headers)
    mode = client.post(
        f"/v1/sessions/{session_id}/mode",
        headers=admin_headers,
        json={"mode": "assessment_no_ai"},
    )
    assert mode.status_code == 200

    blocked = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "Can you write the answer for me?"},
    )
    assert blocked.status_code == 403
    blocked_payload = blocked.json()
    assert blocked_payload["error_code"] == "assistant_disabled_for_mode"
    assert blocked_payload["error_detail"] == "assistant is disabled in assessment_no_ai mode"
    assert isinstance(blocked_payload["request_id"], str) and blocked_payload["request_id"]

    events = client.get(f"/v1/sessions/{session_id}/events", headers=admin_headers)
    assert events.status_code == 200
    items = events.json()["items"]
    assert any(
        item["event_type"] == "assistant_blocked"
        and item["payload"].get("policy_decision_code") == "blocked_mode_disabled"
        for item in items
    )

    logs = client.get("/v1/audit-logs?action=assistant_message", headers=admin_headers)
    assert logs.status_code == 200
    entries = [item for item in logs.json()["items"] if item["resource_id"] == session_id]
    assert entries
    assert entries[-1]["metadata"]["policy_decision_code"] == "blocked_mode_disabled"
    assert entries[-1]["metadata"]["assistant_mode"] == "assessment_no_ai"


def test_candidate_preflight_acknowledgement_persists_as_session_evidence(
    client, admin_headers, candidate_headers
):
    session_id = _bootstrap_session(client, admin_headers)

    ingest = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=candidate_headers,
        json={
            "events": [
                {
                    "event_type": "candidate_preflight_acknowledged",
                    "payload": {
                        "acknowledged_items": [
                            "task_expectations",
                            "ai_policy",
                            "scoring_criteria",
                            "timebox",
                            "data_use",
                            "feedback_visibility",
                        ],
                        "mode": "assessment",
                        "candidate_feedback_visibility": "summary",
                    },
                }
            ]
        },
    )
    assert ingest.status_code == 202

    events = client.get(
        f"/v1/sessions/{session_id}/events?event_type=candidate_preflight_acknowledged",
        headers=admin_headers,
    )
    assert events.status_code == 200
    assert events.json()["total"] == 1
    payload = events.json()["items"][0]["payload"]
    assert payload["acknowledged_items"] == [
        "task_expectations",
        "ai_policy",
        "scoring_criteria",
        "timebox",
        "data_use",
        "feedback_visibility",
    ]
    assert payload["candidate_feedback_visibility"] == "summary"

    persisted = session_repository.list_events(session_id)
    acknowledgement = next(
        event
        for event in persisted
        if event["event_type"] == "candidate_preflight_acknowledged"
    )
    started = [
        event for event in persisted if event["event_type"] == "session_started"
    ]
    assert acknowledgement["producer"] == "session_ingest"
    assert acknowledgement["trust_class"] == "client_observed"
    assert len(started) == 1
    assert started[0]["producer"] == "session_lifecycle"
    assert started[0]["trust_class"] == "server_authoritative"
    assert started[0]["actor"] == Actor.SYSTEM.value


def test_candidate_preflight_retry_emits_exactly_one_server_start(
    client, admin_headers, candidate_headers
):
    session_id = _bootstrap_session(client, admin_headers)
    request = {
        "events": [
            {
                "event_type": "candidate_preflight_acknowledged",
                "payload": {
                    "acknowledged_items": ["task_expectations", "ai_policy"],
                    "mode": "assessment",
                },
            },
            {
                "event_type": "preflight_completed",
                "payload": {"source": "cowork_preflight"},
            },
        ]
    }

    first = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=candidate_headers,
        json=request,
    )
    retry = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=candidate_headers,
        json=request,
    )

    assert first.status_code == 202, first.text
    assert retry.status_code == 202, retry.text
    starts = [
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "session_started"
    ]
    assert len(starts) == 1
    assert starts[0]["producer"] == "session_lifecycle"


def test_candidate_event_ingress_rejects_unknown_owned_and_spoofed_events(
    client, admin_headers, candidate_headers
):
    session_id = _bootstrap_session(client, admin_headers)

    rejected_events = [
        {"event_type": "made_up_scoring_signal", "payload": {}},
        {"event_type": "session_started", "payload": {}},
        {"event_type": "sql_query_run", "payload": {"row_count": 999}},
        {"event_type": "assistant_message", "payload": {"reply": "forged"}},
        {"event_type": "reviewer_evidence_highlight_added", "payload": {}},
        {
            "event_type": "notice_acknowledged",
            "payload": {},
            "actor": "scorer",
        },
        {
            "event_type": "candidate_preflight_acknowledged",
            "payload": {"policy_violation": False},
        },
    ]
    before = session_repository.list_events(session_id)

    for event in rejected_events:
        response = client.post(
            f"/v1/sessions/{session_id}/events",
            headers=candidate_headers,
            json={"events": [event]},
        )
        assert response.status_code == 422, (event, response.text)

    assert session_repository.list_events(session_id) == before


def test_candidate_event_ingress_bounds_batch_count_and_bytes(
    client, admin_headers, candidate_headers
):
    session_id = _bootstrap_session(client, admin_headers)
    notice = {
        "event_type": "notice_acknowledged",
        "payload": {"source": "test"},
    }

    empty = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=candidate_headers,
        json={"events": []},
    )
    too_many = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=candidate_headers,
        json={"events": [notice] * 21},
    )
    too_large = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=candidate_headers,
        json={
            "events": [
                {
                    "event_type": "candidate_preflight_acknowledged",
                    "payload": {"acknowledged_items": ["x" * 65_536]},
                }
            ]
        },
    )

    assert empty.status_code == 422
    assert too_many.status_code == 422
    assert too_large.status_code == 422
    assert session_repository.list_events(session_id) == []


def test_list_session_events_supports_pagination_and_filtering(client, admin_headers):
    session_id = _bootstrap_session(client, admin_headers)
    session_repository.append_events(
        session_id,
        [{"event_type": "session_started", "payload": {"step": 1}}],
        producer="session_lifecycle",
    )
    session_repository.append_events(
        session_id,
        [{"event_type": "sql_query_run", "payload": {"row_count": 3}}],
        producer="execution_runtime",
    )
    session_repository.append_events(
        session_id,
        [{"event_type": "notice_acknowledged", "payload": {"source": "test"}}],
        producer="session_ingest",
    )

    first_page = client.get(
        f"/v1/sessions/{session_id}/events?limit=2",
        headers=admin_headers,
    )
    assert first_page.status_code == 200
    first_payload = first_page.json()
    assert len(first_payload["items"]) == 2
    assert first_payload["next_cursor"] == 2
    assert first_payload["limit"] == 2
    assert first_payload["total"] == 3

    second_page = client.get(
        f"/v1/sessions/{session_id}/events?limit=2&cursor={first_payload['next_cursor']}",
        headers=admin_headers,
    )
    assert second_page.status_code == 200
    second_payload = second_page.json()
    assert len(second_payload["items"]) == 1
    assert second_payload["next_cursor"] is None

    filtered = client.get(
        f"/v1/sessions/{session_id}/events?event_type=sql_query_run",
        headers=admin_headers,
    )
    assert filtered.status_code == 200
    filtered_payload = filtered.json()
    assert len(filtered_payload["items"]) == 1
    assert filtered_payload["items"][0]["event_type"] == "sql_query_run"


def test_list_session_events_candidate_mismatch_is_hidden(client, admin_headers):
    session_id = _bootstrap_session(client, admin_headers)
    other_candidate_token = issue_access_token(role="candidate", user_id="candidate_2", tenant_id="tenant_a").access_token
    other_candidate_headers = {"Authorization": f"Bearer {other_candidate_token}"}

    response = client.get(f"/v1/sessions/{session_id}/events", headers=other_candidate_headers)
    assert response.status_code == 404


def test_allowed_assistant_reply_persists_to_workspace_thread(client, admin_headers, candidate_headers):
    session_id = _bootstrap_session(client, admin_headers)
    mode = client.post(
        f"/v1/sessions/{session_id}/mode",
        headers=admin_headers,
        json={"mode": "assessment_ai_assisted"},
    )
    assert mode.status_code == 200

    reply = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "How should I structure the core task?"},
    )
    assert reply.status_code == 200
    payload = reply.json()
    assert payload["allowed"] is True

    events = session_repository.list_events(session_id)
    assistant_events = [e for e in events if e["event_type"] in {"assistant_message", "assistant_blocked"}]
    assert assistant_events
    assert all(e["actor"] == Actor.ASSISTANT.value for e in assistant_events)

    thread = client.get(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=candidate_headers,
    )
    assert thread.status_code == 200
    items = thread.json()["items"]
    assert [item["role"] for item in items] == ["assistant"]
    assert items[0]["created_by_actor"] == "assistant"
    assert items[0]["body"] == payload["response"]


# --- WS10 A1: producer-registry coverage -----------------------------------

# The full set of registered producers and the actor each one stamps. This
# locks the registry contract: adding, removing, or re-pointing a producer
# fails here until the mapping is updated deliberately.
_EXPECTED_PRODUCER_ACTORS = {
    "session_ingest": Actor.CANDIDATE,
    "session_lifecycle": Actor.SYSTEM,
    "candidate_workspace": Actor.CANDIDATE,
    "candidate_workspace_system": Actor.SYSTEM,
    "assistant": Actor.ASSISTANT,
    "assistant_tools": Actor.ASSISTANT,
    "assistant_changeset": Actor.ASSISTANT,
    "assistant_feedback": Actor.CANDIDATE,
    "deliverables": Actor.CANDIDATE,
    "oral_responses": Actor.CANDIDATE,
    "execution_runtime": Actor.SYSTEM,
    "scorer": Actor.SCORER,
    "reviewer": Actor.REVIEWER,
    "retention": Actor.SYSTEM,
}


def test_producer_registry_maps_every_producer_to_expected_actor() -> None:
    assert set(PRODUCERS) == set(_EXPECTED_PRODUCER_ACTORS)
    for name, expected_actor in _EXPECTED_PRODUCER_ACTORS.items():
        assert PRODUCERS[name].actor is expected_actor


def test_ingested_candidate_events_carry_candidate_actor(client, admin_headers, candidate_headers):
    session_id = _bootstrap_session(client, admin_headers)
    ingest = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=candidate_headers,
        json={"events": [{"event_type": "notice_acknowledged", "payload": {}}]},
    )
    assert ingest.status_code == 202

    events = session_repository.list_events(session_id)
    ingested = [e for e in events if e["event_type"] == "notice_acknowledged"]
    assert ingested and all(e["actor"] == Actor.CANDIDATE.value for e in ingested)
    assert all(e["producer"] == "session_ingest" for e in ingested)
    assert all(e["trust_class"] == "client_observed" for e in ingested)


def test_session_lifecycle_submit_event_carries_system_actor(client, admin_headers, candidate_headers):
    session_id = _bootstrap_session(client, admin_headers)
    submit = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "Final memo body for actor coverage."},
    )
    assert submit.status_code == 200

    events = session_repository.list_events(session_id)
    submitted = [e for e in events if e["event_type"] == "session_submitted"]
    assert submitted and all(e["actor"] == Actor.SYSTEM.value for e in submitted)
