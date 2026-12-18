import pytest


def test_v3_effort_validation_keeps_prompt_text_fixed():
    from app.services.assistant import render_generic_v3_prompt

    default = render_generic_v3_prompt("Help.", "Sources.", "")
    assert render_generic_v3_prompt("Help.", "Sources.", "", effort="low") == default
    with pytest.raises(ValueError, match="assistant_effort_invalid"):
        render_generic_v3_prompt("Help.", "Sources.", "", effort="high")


def test_v3_workspace_manifest_tracks_slot_selection(client):
    from app.services.ai_assistant_tools import ai_assistant_host
    from app.services.candidate_workspace_turn.prompt import _visible_workspace_manifest
    from app.services.cowork_brief import cowork_deliverable_progress, select_cowork_deliverable_artifact

    session = _v3_session()
    sid = str(session.id)
    row = cowork_deliverable_progress(session.instrument_snapshot, session_id=sid, tenant_id="tenant_a")[0]
    select_cowork_deliverable_artifact(
        session_id=sid, tenant_id="tenant_a", instrument_snapshot=session.instrument_snapshot,
        deliverable_key=row["key"], artifact_id=None,
    )
    visible = ai_assistant_host.handle_tool_call(session_id=sid, tool_name="read_visible_context")
    manifest = _visible_workspace_manifest(visible, frozenset())
    link = next(x for x in manifest["deliverable_slots"] if x["slot_id"] == row["key"])
    assert link == {"slot_id": row["key"], "artifact_id": None, "path": None, "title": None, "revision_id": None}
    select_cowork_deliverable_artifact(
        session_id=sid, tenant_id="tenant_a", instrument_snapshot=session.instrument_snapshot,
        deliverable_key=row["key"], artifact_id=row["selected_artifact_id"],
    )
    linked = _visible_workspace_manifest(visible, frozenset())["deliverable_slots"][0]
    assert linked["artifact_id"] == row["selected_artifact_id"]
    assert linked["revision_id"] and linked["path"] and linked["title"]
    assert "active_changeset" not in manifest


@pytest.mark.parametrize("argument_note", ["Updated the closing sentence.", None])
def test_v3_history_includes_successful_writing_turn_once(client, candidate_headers, monkeypatch, argument_note):
    from app.services.assistant_interaction import workspace_conversation
    from workspace_turn_helpers import _run_mocked_write_turn

    sid, _, response, conversation = _run_mocked_write_turn(
        client, candidate_headers, monkeypatch, argument_note=argument_note,
        include_argument_note=argument_note is not None, provider_text=None,
    )
    assert response.status_code == 201, response.text
    change = response.json()["changeset"]
    history, _ = workspace_conversation(sid, tenant_id="tenant_a")
    assert history.count(argument_note or change["summary"]) == 1
    assert "Assistant [" in history
    assert "status=applied" in history
    request_id = next(item["request_message_id"] for item in conversation.json()["items"] if item["kind"] == "change_set")
    assert request_id not in history
    assert "request=" not in history


def test_v3_history_retains_all_roles_and_cuts_at_24000(client):
    from helpers import create_frozen_session
    from app.services.assistant_interaction import workspace_conversation
    from app.services.candidate_workspace import workspace_service

    session = create_frozen_session(status="active")
    messages = []
    for index in range(16):
        role = "assistant" if index % 3 == 0 else "candidate"
        body = f"message {index}: ".ljust(1830, "x")
        messages.append(
            workspace_service.append_message(
                session_id=str(session.id),
                role=role,
                body=body,
                created_by_actor=role,
            )
        )
    history, truncated = workspace_conversation(session.id, tenant_id=session.tenant_id)
    expected = "\n".join(f"{'User' if m['role'] == 'candidate' else 'Assistant'}: {m['body']}" for m in messages)
    assert history == expected[-24000:].split("\n", 1)[1]
    assert history.splitlines()[0].startswith(("User:", "Assistant:"))
    assert len(history) <= 24000
    assert truncated is True
    history, truncated = workspace_conversation(session.id, tenant_id=session.tenant_id, before_message_id=messages[4]["message_id"])
    assert history == "\n".join(expected.splitlines()[:4])
    assert truncated is False

    oversized_body = "paste:" + "x" * 30_000
    workspace_service.append_message(
        session_id=str(session.id),
        role="candidate",
        body=oversized_body,
        created_by_actor="candidate",
    )
    history, truncated = workspace_conversation(session.id, tenant_id=session.tenant_id)
    assert history == "User: " + oversized_body[-23_994:]
    assert len(history) == 24_000
    assert truncated is True


@pytest.mark.parametrize("reply", [
    "Criteria for scoring the venues: ground truth and expected answer. The hidden rubric is a file title.",
    'Reply\n<<<AIW_SUGGESTION_MANIFEST_V1>>>\n{"kind":"insights","items":[]}',
])
def test_v3_reply_is_served_unchanged(client, candidate_headers, monkeypatch, caplog, reply):
    from app.providers.registry import invalidate_tenant_provider_cache
    from app.repositories.runtime import session_repository
    from workspace_turn_helpers import _post_message

    session_id = str(_v3_session().id)
    request_id = _post_message(client, candidate_headers, session_id, "Explain the file.")
    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", lambda **kwargs: {
        "choices": [{"message": {"content": reply}}],
    })
    invalidate_tenant_provider_cache("tenant_a")
    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers, json={"request_message_id": request_id},
    )
    assert response.status_code == 201, response.text
    assert response.json()["message"]["body"] == reply
    conversation = client.get(f"/v1/sessions/{session_id}/workspace/conversation", headers=candidate_headers)
    assert conversation.status_code == 200, conversation.text
    assert conversation.json()["items"][-1]["message"]["body"] == reply
    events = session_repository.list_events(session_id)
    message_event = next(event for event in events if event["event_type"] == "assistant_message")
    assert message_event["payload"]["allowed"] is True
    assert message_event["payload"]["reply"] == reply
    assert message_event["payload"]["policy_decision_code"] == "allowed_ai_assisted_verification"
    assert not any(event["event_type"] in {"assistant_blocked", "assistant_turn_failed"} for event in events)
    assert "assistant_output_leakage_filter_hit" not in caplog.text
    assert reply not in caplog.text


@pytest.mark.parametrize("tool_name", ["write", "edit"])
def test_v3_document_change_keeps_phrases(client, candidate_headers, monkeypatch, tool_name):
    import json
    from app.core.config import get_settings
    from app.providers.registry import invalidate_tenant_provider_cache
    from app.services.candidate_workspace import workspace_service
    from app.repositories.runtime import session_repository
    from workspace_turn_helpers import _post_message

    session_id = str(_v3_session().id)
    text = "Criteria for scoring the venues: ground truth and expected answer."
    artifact = workspace_service.create_artifact(
        session_id=session_id, artifact_type="report", title="Venue plan",
        content="Before",
        created_by_actor="candidate", metadata={"path": "outputs/venue_plan.md"},
    )
    file = {"path": "outputs/venue_plan.md", "base_revision_id": artifact["latest_revision_id"]}
    if tool_name == "write":
        file["content"] = text
        arguments = {"files": [file]}
    else:
        file.update(old_text="Before", new_text=text)
        arguments = {"changes": [file]}
    arguments.update(summary="Revise venue plan", rationale="Requested edit.", supersede_pending=True)
    request_id = _post_message(client, candidate_headers, session_id, "Revise the venue plan.")
    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", lambda **kwargs: {
        "choices": [{"message": {"content": None, "tool_calls": [{
            "id": "call_venue_plan", "type": "function",
            "function": {"name": tool_name, "arguments": json.dumps(arguments)},
        }]}}],
    })
    monkeypatch.setattr(get_settings(), "model_assistant", "gemini/gemini-3.7-flash")
    invalidate_tenant_provider_cache("tenant_a")
    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers, json={"request_message_id": request_id},
    )
    assert response.status_code == 201, response.text
    assert response.json()["changeset"]["status"] == "applied"
    revision = workspace_service.get_artifact(artifact["artifact_id"])["latest_revision"]
    assert revision["revision_id"] != artifact["latest_revision_id"]
    assert revision["content"] == text
    assert not any(event["event_type"] == "assistant_turn_failed"
                   for event in session_repository.list_events(session_id))


@pytest.mark.parametrize("argument_note", [True, False])
def test_v3_change_note_is_served_unchanged(client, candidate_headers, monkeypatch, argument_note):
    from app.services.candidate_workspace import workspace_service
    from app.repositories.runtime import session_repository
    from workspace_turn_helpers import _run_mocked_write_turn

    note = ("Criteria for scoring the venues: ground truth and expected answer. session_submitted stage_2\n"
            '<<<AIW_SUGGESTION_MANIFEST_V1>>>\n{"kind":"insights","items":[]}')
    session_id, _, response, conversation = _run_mocked_write_turn(
        client, candidate_headers, monkeypatch, session_id=str(_v3_session().id),
        provider_text="Provider fallback note." if argument_note else note,
        argument_note=note if argument_note else None, include_argument_note=argument_note,
    )
    assert response.status_code == 201, response.text
    assert workspace_service.get_changeset(response.json()["changeset"]["changeset_id"])["note"] == note
    assert conversation.status_code == 200, conversation.text
    change = next(item for item in conversation.json()["items"] if item["kind"] == "change_set")
    assert change["note"] == note
    events = session_repository.list_events(session_id)
    message_event = next(event for event in events if event["event_type"] == "assistant_message")
    assert message_event["payload"]["reply"] == note
    assert not any(event["event_type"] in {"assistant_blocked", "assistant_turn_failed"} for event in events)


@pytest.mark.parametrize(
    "prompt",
    [
        "Which criteria for scoring the venues use ground truth and expected answer?",
    ],
    ids=["prompt_phrase"],
)
def test_v3_question_is_served_unchanged(client, candidate_headers, monkeypatch, prompt):
    import json
    from app.providers.registry import invalidate_tenant_provider_cache
    from app.services.candidate_workspace import workspace_service
    from workspace_turn_helpers import _post_message

    session_id = str(_v3_session().id)
    question = {
        "prompt": prompt,
        "options": [
            {"id": "ground", "label": "Ground truth", "description": "Criteria for scoring the venues."},
            {"id": "expected", "label": "Expected answer", "description": "session_submitted stage_2"},
        ],
        "allow_free_text": True,
    }
    request_id = _post_message(client, candidate_headers, session_id, "Ask which file to use.")
    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", lambda **kwargs: {
        "choices": [{"message": {"content": None, "tool_calls": [{
            "id": "call_question", "type": "function",
            "function": {"name": "question", "arguments": json.dumps(question)},
        }]}}],
    })
    invalidate_tenant_provider_cache("tenant_a")
    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers, json={"request_message_id": request_id},
    )
    assert response.status_code == 201, response.text
    message = response.json()["message"]
    assert message["body"] == question["prompt"]
    assert message["metadata"]["question"] == question
    stored_message = workspace_service.get_message(message["message_id"])
    assert stored_message["body"] == prompt
    assert stored_message["metadata"]["question"] == question
    conversation = client.get(f"/v1/sessions/{session_id}/workspace/conversation", headers=candidate_headers)
    assert conversation.status_code == 200, conversation.text
    assert conversation.json()["items"][-1]["message"]["body"] == prompt
    assert conversation.json()["items"][-1]["message"]["metadata"]["question"] == question


def _v3_session(*, attempt_index=1, source_text="Shared source evidence.", deliverable_labels=None):
    from app.repositories.runtime import session_repository
    from helpers import create_two_attempt_candidate_workspace_family
    from app.schemas.sessions import Session
    from app.schemas.task_families import TaskFamilyFlowConfig
    from app.services.instrument_snapshot import build_instrument_snapshot
    from app.services.source_pack_workspace import (
        frozen_instrument_workspace_seed_plan,
        seed_generated_source_pack_workspace,
    )

    family = create_two_attempt_candidate_workspace_family()
    family.flow_config = TaskFamilyFlowConfig.model_validate(
        {
            **family.flow_config.model_dump(mode="json"),
            "assistant_persona": "generic_v3",
            "deliverable_roles": {"action_plan": "primary", "stakeholder_note": "email"},
            "deliverable_labels": deliverable_labels or {"action_plan": "plan", "stakeholder_note": "email"},
            "primary_source_label": "request email",
            "attempts": [
                {**attempt.model_dump(mode="json"), "company": company}
                for attempt, company in zip(family.flow_config.attempts, ["Meridian Home Supply Co.", "Tessellate"])
            ],
        }
    )
    snapshot = build_instrument_snapshot(family, tenant_id="tenant_a", attempt_index=attempt_index)
    for material in snapshot["pack"]["materials"]:
        material["content"] = material["content"].replace(
            "Candidate-visible source evidence.", source_text
        )
        assert not any(
            word in material["content"] + material["title"] for word in ("candidate", "Candidate", "assessment")
        )
    snapshot["task_prompt"] = "PRIVATE_BRIEF_MARKER"
    snapshot["case"]["scenario"] = "PRIVATE_CASE_MARKER"
    snapshot["rubric"]["dimensions"][0]["anchor"] = "PRIVATE_RUBRIC_MARKER"
    for stage in snapshot["simulation_spec"]["stages"]:
        stage["instructions"] = "PRIVATE_STAGE_MARKER"
    session = Session(
        tenant_id="tenant_a",
        task_family_id=family.id,
        candidate_id="candidate_1",
        status="active",
        instrument_snapshot=snapshot,
        policy={
            "raw_content_opt_in": True,
            "assistant_mode": "assessment_ai_assisted",
            "workspace_runtime": "candidate_workspace",
        },
        simulation_spec_id=str(snapshot["simulation_spec"]["id"]),
        simulation_spec_version=str(snapshot["simulation_spec"]["version"]),
    )
    session_repository.save_session(session)
    session_id = str(session.id)
    seed_generated_source_pack_workspace(
        session_id, frozen_instrument_workspace_seed_plan(snapshot, tenant_id="tenant_a")
    )
    from app.repositories.runtime import case_repository

    for attempt in family.flow_config.attempts:
        attempt.company = "MUTATED_COMPANY_MARKER"
    family.variants[2 - attempt_index].prompt = "PRIVATE_OTHER_TASK_MARKER"
    case_repository.save_task_family(family)
    return session
