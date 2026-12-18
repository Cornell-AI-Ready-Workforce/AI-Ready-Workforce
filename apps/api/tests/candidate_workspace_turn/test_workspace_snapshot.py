"""File revisions in the first Assistant request and in later tool reads."""

import json

from app.providers.registry import invalidate_tenant_provider_cache
from app.services import candidate_workspace_assistant_turn as turns
from app.services.candidate_workspace import workspace_service
from test_assistant_persona_v3 import _v3_session
from workspace_turn_helpers import _post_message


def test_request_uses_one_current_file_list_and_the_read_tool_sees_a_later_save(
    client, candidate_headers, monkeypatch
):
    sid = str(_v3_session().id)
    path = "outputs/minutes.md"
    artifact = workspace_service.create_artifact(
        session_id=sid, artifact_type="report", title="Minutes", content="Original.",
        created_by_actor="candidate", metadata={"path": path},
    )
    aid = artifact["artifact_id"]
    versions = [workspace_service.get_artifact(aid)["latest_revision_id"]]

    def save(text):
        workspace_service.append_revision(
            artifact_id=aid, base_revision_id=versions[-1], content=text,
            created_by_actor="candidate", metadata={"path": path},
        )
        versions.append(workspace_service.get_artifact(aid)["latest_revision_id"])

    list_files = workspace_service.list_artifacts
    sources = [f["artifact_id"] for f in list_files(sid) if f["status"] == "source"]
    mid = _post_message(client, candidate_headers, sid, "What do the minutes say?", sources,
                        {"open_artifact_path": path})
    loads = []
    requests = []
    run = turns._run_tool_steps

    def count_files(session_id):
        loads.append(session_id)
        return list_files(session_id)

    def save_before_request(**kwargs):
        save("First update.")
        return run(**kwargs)

    def completion(**kwargs):
        requests.append((len(loads), kwargs["messages"][-1]["content"]))
        if len(requests) == 1:
            save("Second update.")
            return {"choices": [{"message": {"content": None, "tool_calls": [
                {"id": "read-minutes", "type": "function",
                 "function": {"name": "read", "arguments": json.dumps({"path": path})}},
            ]}}]}
        return {"choices": [{"finish_reason": "stop", "message": {"content": "Second update."}}]}

    monkeypatch.setattr(workspace_service, "list_artifacts", count_files)
    monkeypatch.setattr(turns, "_run_tool_steps", save_before_request)
    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")
    response = client.post(f"/v1/sessions/{sid}/workspace/assistant/turn", headers=candidate_headers,
                           json={"request_message_id": mid})
    assert response.status_code == 201, response.text
    (before, prompt), (_, read) = requests
    assert "Shared source evidence." in prompt and f"User currently has {path} open." in prompt
    assert versions[1] in prompt
    assert json.loads(read)["revision_id"] == versions[2]
    assert "Second update." in read
    assert versions[0] not in prompt
    assert before == 1
