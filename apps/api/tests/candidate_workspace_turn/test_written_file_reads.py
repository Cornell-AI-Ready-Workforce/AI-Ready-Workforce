import json
from uuid import uuid4

import pytest
from helpers import create_frozen_session

from app.core.config import get_settings
from app.providers.registry import invalidate_tenant_provider_cache
from app.repositories.runtime import session_repository
from app.repositories.store import store
from app.services.ai_assistant_tools import ai_assistant_host
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_turn import loop
from workspace_turn_helpers import _artifact, _post_message, _session, _write_arguments


@pytest.fixture
def rendered_reads(monkeypatch):
    calls = []
    render = loop._render_prompt

    def record(**kwargs):
        calls.append(kwargs["carried_file_reads"])
        return render(**kwargs)

    monkeypatch.setattr(loop, "_render_prompt", record)
    return calls


def _write_call(arguments):
    return {"choices": [{"message": {"tool_calls": [{
        "id": "call_write", "type": "function",
        "function": {"name": "write", "arguments": json.dumps(arguments)},
    }]}}]}


@pytest.fixture
def run_turn(client, candidate_headers, monkeypatch):
    monkeypatch.setattr(get_settings(), "model_assistant", "gemini/gemini-3.7-flash")

    def run(session_id, completion):
        monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
        invalidate_tenant_provider_cache("tenant_a")
        request_id = _post_message(client, candidate_headers, session_id, "Update the plan.")
        return client.post(
            f"/v1/sessions/{session_id}/workspace/assistant/turn",
            headers=candidate_headers,
            json={"request_message_id": request_id},
        )

    return run


def test_second_turn_carries_the_written_file_and_can_write_again(run_turn, rendered_reads):
    session_id = _session()
    first = run_turn(session_id, lambda **_: _write_call({
        "summary": "Add plan", "rationale": "Requested draft",
        "files": [{"path": "outputs/kickoff_email.md", "content": "Stored plan 🙂\n" * 4_000}],
    }))
    assert first.status_code == 201, first.text
    assert first.json()["changeset"]["status"] == "applied"
    assert rendered_reads == [[]]
    artifact, = workspace_service.list_artifacts(session_id)
    expected = ai_assistant_host.handle_tool_call(
        session_id=session_id, tool_name="read", arguments={"artifact_id": artifact["artifact_id"]},
        attached_source_ids=frozenset(),
    )
    assert expected["truncated"] is True

    def second_write(**_):
        carried, = rendered_reads[-1]
        assert carried == expected
        return _write_call(_write_arguments(
            {**artifact, "latest_revision_id": carried["revision_id"]}, "Revised plan",
            summary="Revise plan", rationale="Requested revision",
        ))

    second = run_turn(session_id, second_write)
    assert second.status_code == 201, second.text
    assert second.json()["changeset"]["status"] == "applied"
    assert rendered_reads == [[], [expected]]
    assert workspace_service.get_artifact(artifact["artifact_id"])["latest_revision"]["content"] == "Revised plan"
    assert not store.candidate_workspace_tool_invocations.values_where(session_id=session_id, tool_name="read")
    context_reads = [event for event in session_repository.list_events(session_id)
                     if event["event_type"] == "assistant_context_read" and event["payload"].get("tool") == "read"]
    assert len(context_reads) == 1  # The explicit read used for comparison.


@pytest.mark.parametrize("change", ["save", "restore"])
def test_participant_revision_displaces_the_written_read(
    run_turn, rendered_reads, client, candidate_headers, change,
):
    session_id = str(create_frozen_session(status="active", policy={
        "raw_content_opt_in": True,
        "assistant_mode": "assessment_ai_assisted",
        "workspace_runtime": "candidate_workspace",
        "direct_edit_capability_version": "1.0",
    }).id)
    original = _artifact(session_id)
    first = run_turn(session_id, lambda **_: _write_call(_write_arguments(
        original, "Assistant plan", summary="Revise plan", rationale="Requested revision",
    )))
    assert first.status_code == 201, first.text
    assert first.json()["changeset"]["status"] == "applied"
    artifact_id = original["artifact_id"]
    current = workspace_service.get_artifact(artifact_id)
    endpoint = f"/v1/sessions/{session_id}/workspace/artifacts/{artifact_id}/revisions"
    body = {
        "base_revision_id": current["latest_revision_id"],
        "base_content_hash": current["latest_revision"]["content_hash"],
        "client_save_id": str(uuid4()),
    }
    if change == "save":
        body["content"] = "Participant plan"
    else:
        endpoint += f"/{original['latest_revision_id']}/restore"
    changed = client.post(endpoint, headers=candidate_headers, json=body)
    assert changed.status_code == 201, changed.text
    latest = changed.json()["artifact"]["latest_revision"]
    assert latest["revision_id"] != current["latest_revision_id"]
    assert latest["creation_reason"] == f"candidate_{change}"

    second = run_turn(session_id, lambda **_: {"choices": [{"message": {"content": "Done."}}]})
    assert second.status_code == 201, second.text
    assert rendered_reads == [[], []]
