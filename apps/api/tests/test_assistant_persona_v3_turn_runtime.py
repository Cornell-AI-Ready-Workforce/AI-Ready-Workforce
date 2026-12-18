import pytest

from app.services.assistant import prepare_assistant_reply

from test_assistant_persona_v3 import _v3_session


@pytest.mark.parametrize(
    ("history_size", "attempt_index", "company"), [(0, 1, "Meridian Home Supply Co."), (16, 2, "Tessellate")]
)
def test_v3_recorded_prompt_excludes_private_context(
    client, candidate_headers, monkeypatch, history_size, attempt_index, company
):
    import json
    from uuid import UUID
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.model_calls import LLMCallRecordModel
    from app.providers.registry import invalidate_tenant_provider_cache
    from app.repositories.runtime import session_repository

    session = _v3_session(attempt_index=attempt_index)
    session_id = str(session.id)

    from copy import deepcopy
    from app.schemas.memory import MemoryEntry
    from app.services.memory import memory_projection_service
    from app.services.assistant_interaction import prepare_assistant_interaction
    from test_assistant_interaction import _candidate

    for source, marker in (
        ("rubric", "PRIVATE_RUBRIC_MARKER"),
        ("case_spec", "PRIVATE_CASE_MARKER"),
        ("task_family", "PRIVATE_OTHER_TASK_MARKER"),
    ):
        memory_projection_service.upsert_entry(
            MemoryEntry(
                tenant_id="tenant_a",
                layer="content",
                source_entity_type=source,
                source_entity_id=str(session.task_family_id),
                source_type="admin_approved",
                status="active",
                visibility_scope=["candidate"],
                reviewed_by="test_curator",
                text_content=f"Date context: {marker}",
            )
        )
    session_repository.append_events(
        session.id,
        [
            {
                "event_type": "assistant_message",
                "payload": {"message": "Please read the email.", "reply": "The email is available."},
            }
        ],
        producer="assistant",
    )
    legacy_snapshot = deepcopy(session.instrument_snapshot)
    legacy_snapshot.pop("assistant_persona")
    legacy = prepare_assistant_interaction(
        session_id=session.id,
        session=session.model_copy(update={"instrument_snapshot": legacy_snapshot}),
        user=_candidate(),
        message="What date is listed?",
        purpose="candidate_workspace_assistant_turn",
    )
    for marker in (
        "PRIVATE_RUBRIC_MARKER",
        "PRIVATE_CASE_MARKER",
        "PRIVATE_OTHER_TASK_MARKER",
        "same confidence",
        "PRIVATE_STAGE_MARKER",
    ):
        assert marker in legacy.reply.prompt

    def forbidden_memory(*args, **kwargs):
        raise AssertionError("v3 must not assemble assessment memory")

    monkeypatch.setattr("app.services.assistant_interaction.memory_assembler.assemble", forbidden_memory)
    monkeypatch.setattr("app.services.assistant_interaction.session_digest_service.refresh", forbidden_memory)
    sent_messages = []

    def completion(**kwargs):
        assert kwargs["extra_body"]["reasoning_effort"] == "medium"
        assert not {"temperature", "top_p", "top_k", "thinking_budget"} & kwargs.keys()
        model_input = json.dumps([kwargs["messages"], kwargs.get("tools")]).casefold()
        for framing in ("candidate", "assessment", "participant"):
            assert framing not in model_input
        sent_messages.append(kwargs["messages"])
        if attempt_index == 2 and len(sent_messages) == 1:
            return {
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "v3_glob",
                                    "type": "function",
                                    "function": {"name": "glob", "arguments": json.dumps({"pattern": "**/*"})},
                                }
                            ],
                        }
                    }
                ]
            }
        if attempt_index == 2 and len(sent_messages) == 2:
            return {"choices": [{"finish_reason": "length", "message": {"content": "The shared date is"}}]}
        return {"choices": [{"finish_reason": "stop", "message": {"content": " September 8."}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")
    from app.services.candidate_workspace import workspace_service
    from app.services.assistant_interaction import workspace_conversation

    for index in range(history_size):
        role = "assistant" if index % 3 == 0 else "candidate"
        workspace_service.append_message(
            session_id=session_id, role=role, body=f"History item {index}: " + "x" * 1800, created_by_actor=role
        )
    expected_history, truncated = workspace_conversation(session.id, tenant_id=session.tenant_id)
    projection_calls = 0
    project = workspace_service.conversation_items

    def project_once(*args, **kwargs):
        nonlocal projection_calls
        projection_calls += 1
        if projection_calls > 1:
            raise AssertionError("history projection repeated after prompt assembly")
        return project(*args, **kwargs)

    monkeypatch.setattr(workspace_service, "conversation_items", project_once)
    from workspace_turn_helpers import _post_message

    sources = [a["artifact_id"] for a in workspace_service.list_artifacts(session_id) if a["status"] == "source"]
    open_file ={"open_artifact_path": "source_evidence.md"}
    request_id = _post_message(client, candidate_headers, session_id, "What date is listed?", sources, open_file)
    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_id},
    )
    assert response.status_code == 201, response.text
    assert projection_calls == 1
    with SessionLocal() as db:
        records = (
            db.execute(
                select(LLMCallRecordModel)
                .where(LLMCallRecordModel.session_id == session_id)
                .order_by(LLMCallRecordModel.created_at)
            )
            .scalars()
            .all()
        )
    assert len(records) == (1 if attempt_index == 1 else 3)
    assert [message["role"] for message in sent_messages[0]] == ["system", "user"]
    for record, sent in zip(records, sent_messages, strict=True):
        messages = record.request_params["prompt_messages"]
        assert messages == sent
        assert record.purpose == "candidate_workspace_assistant_turn"
        assert record.tenant_id == "tenant_a"
        assert record.session_id == session_id
        assert [message["role"] for message in messages[:2]] == ["system", "user"]
        prompt = json.dumps(messages)
        for forbidden in (
            "PRIVATE_BRIEF_MARKER",
            "PRIVATE_CASE_MARKER",
            "PRIVATE_RUBRIC_MARKER",
            "PRIVATE_STAGE_MARKER",
            "PRIVATE_OTHER_TASK_MARKER",
            "missing_expected_events",
            "current_stage_instructions",
            "allowed_help_types",
            "same confidence",
            "at or below",
            "task_prompt",
        ):
            assert forbidden not in prompt
        assert "Shared source evidence." in prompt
        assert "User currently has source_evidence.md open." in prompt
        assert expected_history in messages[1]["content"]
        assert messages[1]["content"].count("What date is listed?") == 1
        if history_size:
            from app.services.assistant_interaction import HISTORY_TRUNCATED_NOTE

            content = messages[1]["content"]
            assert content.index("## Conversation, oldest first") < content.index(HISTORY_TRUNCATED_NOTE) < content.index(expected_history)
            assert content.count(HISTORY_TRUNCATED_NOTE) == 1
            assert len(expected_history) <= 24000
            assert expected_history.startswith(("User:", "Assistant:"))
            assert "History item 0:" not in prompt
        assert company in messages[0]["content"]
        assert "## Workspace actions" in messages[0]["content"]
        assert "## Workspace actions" not in messages[1]["content"]
        assert messages[1]["content"].endswith("What date is listed?")

    events = [
        event
        for event in session_repository.list_events(UUID(session_id))
        if event["event_type"].startswith("assistant_turn_")
    ]
    assert {e["event_type"] for e in events} == {"assistant_turn_started", "assistant_turn_completed"}
    assert all(e["payload"]["assistant_persona"] == "generic_v3" for e in events)
    started = next(e for e in events if e["event_type"] == "assistant_turn_started")
    completed = next(e for e in events if e["event_type"] == "assistant_turn_completed")
    assert "history_truncated" not in started["payload"]
    assert completed["payload"]["history_truncated"] is truncated


@pytest.mark.parametrize("effort, expected", [(None, "high"), ("low", "low")])
def test_v3_explicit_effort_wins_over_default(client, effort, expected):
    from app.core.security import UserContext
    from app.schemas.tenancy import TenantConfigUpdateRequest
    from app.services.tenant_config import update_tenant_config

    update_tenant_config(
        UserContext(role="admin", user_id="admin_1", organization_id="tenant_a", org_slug="tenant-a"),
        TenantConfigUpdateRequest(ai_policy={"reasoning_effort": "high"}),
    )
    prepared = prepare_assistant_reply(
        "REQUEST_MARKER", "CONTEXT_MARKER", mode="assessment_ai_assisted",
        assistant_persona="generic_v3", company="COMPANY_MARKER", tenant_id="tenant_a",
        reasoning_effort=effort,
    )
    assert prepared.provider.reasoning_effort == expected


@pytest.mark.parametrize("conflict", [False, True])
def test_v3_history_projection_failure_still_records_terminal(client, candidate_headers, monkeypatch, caplog, conflict):
    from app.core.workspace_errors import WorkspaceConflictError
    from app.services.candidate_workspace import workspace_service
    from app.repositories.runtime import session_repository
    from workspace_turn_helpers import _post_message

    session = _v3_session()
    request_id = _post_message(client, candidate_headers, str(session.id), "REQUEST_MARKER")
    calls = 0

    def broken_projection(*args, **kwargs):
        nonlocal calls
        calls += 1
        if conflict:
            raise WorkspaceConflictError("candidate_workspace_conversation_malformed:PRIVATE_ERROR_MARKER")
        raise RuntimeError("projection_unavailable")

    monkeypatch.setattr(workspace_service, "conversation_items", broken_projection)
    response = client.post(
        f"/v1/sessions/{session.id}/workspace/assistant/turn", headers=candidate_headers,
        json={"request_message_id": request_id},
    )
    assert response.status_code == (409 if conflict else 503)
    expected_code = "assistant_turn_history_invalid" if conflict else "assistant_turn_provider_unavailable"
    assert response.json()["error_code"] == expected_code
    assert "PRIVATE_ERROR_MARKER" not in response.text
    assert calls == 1
    events = [e for e in session_repository.list_events(session.id) if e["event_type"].startswith("assistant_turn_")]
    assert [e["event_type"] for e in events] == ["assistant_turn_started", "assistant_turn_failed"]
    assert all("history_truncated" not in e["payload"] for e in events)
    assert events[-1]["payload"]["error_code"] == expected_code
    errors = [record for record in caplog.records
              if record.name == "app.services.candidate_workspace_assistant_turn"]
    assert len(errors) == 1
    exception_class = "WorkspaceConflictError" if conflict else "RuntimeError"
    assert f"exception_class={exception_class} sqlstate=unknown" in errors[0].message
    assert not errors[0].exc_info
    assert "PRIVATE_ERROR_MARKER" not in caplog.text


def test_v3_does_not_build_survey_suggestion_protocol(client, monkeypatch):
    from app.services import assistant

    def unexpected_protocol(*args, **kwargs):
        pytest.fail("generic_v3 built the unused survey protocol")

    monkeypatch.setattr(assistant, "_survey_suggestion_protocol", unexpected_protocol)
    prepared = prepare_assistant_reply(
        "REQUEST_MARKER", "CONTEXT_MARKER", mode="assessment_ai_assisted",
        assistant_persona="generic_v3", company="COMPANY_MARKER", tenant_id="tenant_a",
        template_id="tpl_assessment_survey_signal_v1",
    )
    assert prepared.immediate_outcome is None
    assert prepared.prompt is not None and "CONTEXT_MARKER" in prepared.prompt
    assert prepared.prompt.endswith("REQUEST_MARKER")


def test_v3_persona_on_failure_retry_and_cancel(client, candidate_headers, monkeypatch):
    from app.providers.registry import invalidate_tenant_provider_cache
    from app.repositories.runtime import session_repository
    from workspace_turn_helpers import _post_message

    session = _v3_session()
    session_id = str(session.id)
    request_id = _post_message(client, candidate_headers, session_id, "Read the email.")
    calls = 0

    def completion(**kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise TimeoutError("Synthetic timeout")
        return {"choices": [{"message": {"content": "The email is available."}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")
    endpoint = f"/v1/sessions/{session_id}/workspace/assistant/turn"
    response = client.post(endpoint, headers=candidate_headers, json={"request_message_id": request_id})
    assert response.status_code == 503
    events = session_repository.list_events(session.id)
    failed = next(e for e in events if e["event_type"] == "assistant_turn_failed")
    retry = client.post(
        endpoint,
        headers=candidate_headers,
        json={"request_message_id": request_id, "retry_of_assistant_turn_id": failed["payload"]["assistant_turn_id"]},
    )
    assert retry.status_code == 201, retry.text
    import json

    def capped_write(**kwargs):
        return {
            "choices": [
                {
                    "finish_reason": "length",
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "capped_write",
                                "type": "function",
                                "function": {
                                    "name": "write",
                                    "arguments": json.dumps(
                                        {
                                            "path": "outputs/action_plan.md",
                                            "content": "Draft plan.",
                                            "summary": "Draft plan",
                                            "rationale": "Requested edit.",
                                        }
                                    ),
                                },
                            }
                        ],
                    },
                }
            ]
        }

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", capped_write)
    invalidate_tenant_provider_cache("tenant_a")
    write_id = _post_message(client, candidate_headers, session_id, "Draft the plan.")
    failed_write = client.post(endpoint, headers=candidate_headers, json={"request_message_id": write_id})
    assert failed_write.status_code == 409, failed_write.text
    assert failed_write.json()["error_code"] == "assistant_changeset_prepare_failed"
    cancel_id = _post_message(client, candidate_headers, session_id, "Draft the email.")
    cancelled = client.post(endpoint + "/cancel", headers=candidate_headers, json={"request_message_id": cancel_id})
    assert cancelled.status_code == 200, cancelled.text
    events = [e for e in session_repository.list_events(session.id) if e["event_type"].startswith("assistant_turn_")]
    assert {e["event_type"] for e in events} == {
        "assistant_turn_started",
        "assistant_turn_failed",
        "assistant_turn_retry_requested",
        "assistant_turn_completed",
        "assistant_turn_cancelled",
    }
    assert all(e["payload"]["assistant_persona"] == "generic_v3" for e in events)
    for event in events:
        if event["event_type"] in {"assistant_turn_started", "assistant_turn_retry_requested", "assistant_turn_cancelled"}:
            assert "history_truncated" not in event["payload"]
        else:
            assert event["payload"]["history_truncated"] is False


@pytest.mark.parametrize("company", [None, "   "])
def test_v3_prompt_rejects_missing_company(client, company):
    with pytest.raises(ValueError, match="generic_v3_company_required"):
        prepare_assistant_reply(
            "Help.",
            "",
            mode="assessment_ai_assisted",
            tenant_id="tenant_a",
            assistant_persona="generic_v3",
            company=company,
        )


def test_v3_rejects_legacy_assistant_endpoint(client, candidate_headers, monkeypatch):
    session = _v3_session()

    def forbidden_preparation(**kwargs):
        pytest.fail("The legacy endpoint must reject v3 before preparing a prompt")

    monkeypatch.setattr("app.api.v1.endpoints.assistant.prepare_assistant_interaction", forbidden_preparation)
    response = client.post(
        f"/v1/sessions/{session.id}/assistant/message",
        headers=candidate_headers,
        json={"message": "Help with the email."},
    )
    assert response.status_code == 409, response.text
    assert response.json()["error_code"] == "assistant_persona_unsupported_endpoint"


def test_v3_question_and_bound_context_use_user_labels(client):
    from app.services.candidate_workspace import workspace_service
    from app.services.candidate_workspace_turn.prompt import _assistant_request_content

    session = _v3_session()
    question = workspace_service.append_message(
        session_id=str(session.id),
        role="assistant",
        body="Which date?",
        created_by_actor="assistant",
        metadata={"interaction_type": "question", "question": {
            "prompt": "Which date?",
            "options": [
                {"id": "sep8", "label": "September 8", "description": "Use the booked date."},
                {"id": "sep9", "label": "September 9"},
            ],
            "allow_free_text": True,
        }},
    )
    text = _assistant_request_content(
        session_id=session.id,
        tenant_id="tenant_a",
        assistant_persona="generic_v3",
        request_message={
            "body": "September 8",
            "metadata": {"interaction_type": "question_answer", "question_message_id": question["message_id"],
                         "selected_option_id": "sep8", "free_text": None},
        },
        bound_context_prompt="The room is booked.",
    )
    assert "Options offered: September 8 (Use the booked date.); September 9\n" in text
    assert "User answer: September 8 (Use the booked date.)\n" in text
    assert "the user's linked answer" in text
    assert "The user deliberately added" in text
    assert "candidate" not in text.lower()
