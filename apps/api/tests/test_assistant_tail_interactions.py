import json

import pytest

from workspace_turn_helpers import _post_message, _session, forget_leases
from app.providers.registry import invalidate_tenant_provider_cache
from app.services.candidate_workspace_turn.loop import MAX_ASSISTANT_TOOL_STEPS
from app.repositories.store import store


def test_invalid_interaction_retries_stop_at_the_existing_step_cap(client, candidate_headers, monkeypatch):
    session_id = _session()
    message_id = _post_message(client, candidate_headers, session_id, "Plan this review.")
    calls = []

    def completion(**kwargs):
        calls.append(kwargs)
        return {"choices": [{"message": {"content": None, "tool_calls": [{
            "id": f"invalid-{len(calls)}", "type": "function", "function": {"name": "question", "arguments": "{}"},
        }]}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")
    response = client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
                           json={"request_message_id": message_id})
    assert response.status_code == 409
    assert response.json()["error_code"] == "assistant_turn_tool_step_limit_exceeded"
    assert len(calls) == MAX_ASSISTANT_TOOL_STEPS == 24
    rows = list(store.candidate_workspace_tool_invocations.values())
    assert len(rows) == 24
    assert all(row["status"] == "completed" and row["result"]["error_code"] == "assistant_question_invalid" for row in rows)
    assert list(store.candidate_workspace_change_sets.values()) == []


def test_turn_resumes_a_persisted_interaction_error_after_a_process_crash(client, candidate_headers, monkeypatch):
    class ProcessCrash(BaseException):
        pass

    session_id = _session()
    message_id = _post_message(client, candidate_headers, session_id, "Help me choose.")
    calls = []

    def completion(**kwargs):
        calls.append(kwargs)
        if len(calls) == 2:
            raise ProcessCrash()
        arguments = {} if len(calls) == 1 else {
            "prompt": "Choose one", "options": [{"id": "one", "label": "One"}, {"id": "two", "label": "Two"}],
            "allow_free_text": False,
        }
        return {"choices": [{"message": {"content": None, "tool_calls": [{
            "id": f"call-{len(calls)}", "type": "function", "function": {"name": "question", "arguments": json.dumps(arguments)},
        }]}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")
    from uuid import UUID
    from app.core.security import UserContext
    from app.services.candidate_workspace_assistant_turn import run_candidate_workspace_assistant_turn

    with pytest.raises(ProcessCrash):
        run_candidate_workspace_assistant_turn(
            session_id=UUID(session_id), request_message_id=message_id,
            user=UserContext(role="candidate", user_id="candidate_1", organization_id="tenant_a", org_slug="tenant-a"),
        )
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import update
    from app.db.session import SessionLocal
    from app.models.workspace import CandidateWorkspaceToolInvocationModel
    from app.models.events import EventLogModel

    # Past the resume lease, but still inside the 15-minute orphan window.
    stale = datetime.now(timezone.utc) - timedelta(minutes=9)
    forget_leases()
    with SessionLocal() as db:
        db.execute(update(EventLogModel).where(EventLogModel.session_id == session_id).values(occurred_at=stale))
        db.execute(update(CandidateWorkspaceToolInvocationModel).where(CandidateWorkspaceToolInvocationModel.session_id == session_id).values(updated_at=stale))
        db.commit()
    resumed = client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
                          json={"request_message_id": message_id})
    assert resumed.status_code == 201, resumed.text
    result = json.loads(calls[2]["messages"][-1]["content"])
    assert result["ok"] is False and result["error_code"] == "assistant_question_invalid"
    assert len(list(store.candidate_workspace_tool_invocations.values())) == 2
