"""Generic change tools carry the same consent-governed note through replay."""

import pytest
from test_assistant_persona_v3 import _v3_session

from app.core.config import get_settings
from app.repositories.runtime import session_repository
from app.repositories.store import store
from app.services.candidate_workspace import workspace_service
from .test_attached_sources import _model, _send, _turn

PATH = "outputs/notes.md"


@pytest.mark.parametrize(("tool", "shell"), [("edit", False), ("write", False), ("patch", False), ("patch", True)])
@pytest.mark.parametrize("opt_in", [True, False])
def test_note_appears_once_on_an_applied_change_without_provider_text(
    client, candidate_headers, monkeypatch, request, tool, shell, opt_in,
):
    if shell:
        request.getfixturevalue("docker_executor_backend")
    else:
        monkeypatch.setattr(get_settings(), "session_executor_backend", "disabled")
    model = "gpt-5.3-codex" if tool == "patch" else "gemini/gemini-4-hydrogen"
    monkeypatch.setattr(get_settings(), "model_assistant", model)
    row = _v3_session()
    row.policy.update(raw_content_opt_in=opt_in, direct_edit_capability_version="1.0")
    session_repository.save_session(row)
    session = str(row.id)
    output = workspace_service.create_artifact(
        session_id=session, artifact_type="md", title=PATH, content="Before",
        created_by_actor="candidate", metadata={"path": PATH},
    )
    message = _send(client, candidate_headers, session, "Update my notes.")
    expected = "Update"
    args = dict(summary="Before to After", rationale="Requested", note=expected)
    if tool == "edit":
        args["changes"] = [dict(path=PATH, base_revision_id=output["latest_revision_id"],
                                old_text="Before", new_text="After")]
    elif tool == "patch":
        args["files"] = [dict(path=PATH, base_revision_id=output["latest_revision_id"],
                              hunks=[dict(old_text="Before", new_text="After")])]
    else:
        args["files"] = [dict(path=PATH, base_revision_id=output["latest_revision_id"], content="After")]
    reads = [("read", {"path": PATH})] if tool == "write" else []
    calls = _model(monkeypatch, *reads, (tool, args), "Done.")
    result = _turn(client, candidate_headers, session, message)
    assert ("shell" in {entry["function"]["name"] for entry in calls[0]["tools"]}) == shell
    assert result["kind"] == "change_set"
    saved = store.candidate_workspace_change_sets[result["changeset"]["changeset_id"]]
    assert saved["note"] == expected
    conversation = client.get(f"/v1/sessions/{session}/workspace/conversation", headers=candidate_headers)
    item, = [item for item in conversation.json()["items"] if item["kind"] == "change_set"]
    assert item["note"] == expected
    completed, = [e for e in session_repository.list_events(session) if e["event_type"] == "assistant_turn_completed"]
    if opt_in:
        assert completed["payload"]["note"] == expected
    else:
        assert "note" not in completed["payload"]
    assert _turn(client, candidate_headers, session, message) == result
    assert len(calls) == 1 + len(reads)
    edit, = store.candidate_workspace_tool_invocations.values_where(session_id=session, tool_name=tool)
    assert edit["arguments"]["note"] == expected
    assert workspace_service.get_artifact(output["artifact_id"])["latest_revision"]["content"] == "After"
