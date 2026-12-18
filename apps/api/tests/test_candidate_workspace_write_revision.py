import json

import pytest

from app.providers.registry import invalidate_tenant_provider_cache
from app.repositories.store import store
from app.services.ai_assistant_tools import AssistantChangesetCompileError, ai_assistant_host
from app.services.candidate_workspace import artifact_path, workspace_service
from test_candidate_workspace_change_compilers import _shell_staged_output
from workspace_turn_helpers import _artifact, _post_message, _session


@pytest.fixture
def write_call(client):
    session_id = _session()
    path = "outputs/kickoff_email.md"
    revision_id = _artifact(session_id, path=path)["latest_revision_id"]
    arguments = {
        "summary": "Update file",
        "rationale": "Apply the requested change.",
        "files": [{"path": path, "content": "After"}],
    }
    return session_id, revision_id, arguments


@pytest.mark.parametrize("repeat_in_entry", [True, False], ids=["same_id_in_both", "top_level_only"])
def test_write_top_level_revision_matches_entry_only(write_call, repeat_in_entry):
    session_id, revision_id, arguments = write_call
    file = arguments["files"][0]
    with_entry_id = {**arguments, "files": [dict(file, base_revision_id=revision_id)]}
    top_level = dict(with_entry_id if repeat_in_entry else arguments, base_revision_id=revision_id)
    expected = ai_assistant_host.compile_changeset_tool_call(
        session_id=session_id, tool_name="write", arguments=with_entry_id,
    )

    actual = ai_assistant_host.compile_changeset_tool_call(
        session_id=session_id, tool_name="write", arguments=top_level,
    )

    assert json.dumps(actual.operations) == json.dumps(expected.operations)


def test_unversioned_write_cannot_adopt_a_participant_save(write_call):
    session_id, revision_id, arguments = write_call
    path = arguments["files"][0]["path"]
    memo = next(file for file in workspace_service.list_artifacts(session_id) if artifact_path(file) == path)
    current = workspace_service.append_revision(
        artifact_id=memo["artifact_id"],
        base_revision_id=revision_id,
        content="Participant edit",
        created_by_actor="candidate",
        metadata={"path": path, "source": "candidate"},
    )

    with pytest.raises(AssistantChangesetCompileError, match="^base_revision_id_invalid$"):
        ai_assistant_host.compile_changeset_tool_call(
            session_id=session_id, tool_name="write", arguments=arguments,
        )

    saved = workspace_service.get_artifact(memo["artifact_id"])
    assert saved["latest_revision_id"] == current["latest_revision_id"]
    assert saved["latest_revision"]["content"] == "Participant edit"


def test_mixed_write_cannot_replace_an_unversioned_file(write_call):
    session_id, _, arguments = write_call
    arguments["files"].insert(0, {"path": "outputs/new.md", "content": "New"})
    with pytest.raises(AssistantChangesetCompileError, match="^base_revision_id_invalid$"):
        ai_assistant_host.compile_changeset_tool_call(
            session_id=session_id, tool_name="write", arguments=arguments,
        )


@pytest.mark.parametrize(
    ("top_level_id", "entry_fields", "error"),
    [
        pytest.param("current", {"base_revision_id": "other"}, "changeset_arguments_invalid", id="conflict"),
        pytest.param(None, {}, "base_revision_id_invalid", id="null"),
        pytest.param(1, {}, "base_revision_id_invalid", id="integer"),
        pytest.param("", {}, "base_revision_id_invalid", id="empty"),
        pytest.param("stale", {}, "stale_base_revision", id="stale"),
    ],
)
def test_write_rejects_invalid_top_level_revision(write_call, top_level_id, entry_fields, error):
    session_id, revision_id, arguments = write_call
    arguments["base_revision_id"] = revision_id if top_level_id == "current" else top_level_id
    arguments["files"][0].update(entry_fields)

    with pytest.raises(AssistantChangesetCompileError, match=f"^{error}$"):
        ai_assistant_host.compile_changeset_tool_call(
            session_id=session_id, tool_name="write", arguments=arguments,
        )


@pytest.mark.parametrize("tool_name", ["edit", "patch"])
def test_edit_and_patch_still_reject_top_level_revision(write_call, tool_name):
    session_id, revision_id, arguments = write_call
    file = {"path": arguments["files"][0]["path"], "base_revision_id": revision_id}
    replacement = {"old_text": "Before", "new_text": "After"}
    del arguments["files"]
    if tool_name == "edit":
        arguments["changes"] = [file | replacement]
    else:
        arguments["files"] = [dict(file, hunks=[replacement])]
    ai_assistant_host.compile_changeset_tool_call(
        session_id=session_id, tool_name=tool_name, arguments=arguments,
    )

    with pytest.raises(AssistantChangesetCompileError, match="^changeset_arguments_invalid$"):
        ai_assistant_host.compile_changeset_tool_call(
            session_id=session_id, tool_name=tool_name, arguments=dict(arguments, base_revision_id=revision_id),
        )


def test_multiple_existing_files_each_inherit_top_level_revision(write_call):
    session_id, revision_id, arguments = write_call
    second_path = "outputs/agenda.md"
    second_id = _artifact(session_id, path=second_path)["latest_revision_id"]
    arguments["files"].append({"path": second_path, "content": "New agenda"})
    assert revision_id != second_id

    # The first entry resolves, but the same ID is stale for the second file.
    with pytest.raises(AssistantChangesetCompileError, match="^stale_base_revision$"):
        ai_assistant_host.compile_changeset_tool_call(
            session_id=session_id, tool_name="write", arguments=dict(arguments, base_revision_id=revision_id),
        )


def test_mixed_write_inherits_only_for_existing_file(write_call):
    session_id, revision_id, arguments = write_call
    update = arguments["files"][0]
    new_file = {"path": "outputs/new.md", "content": "New file"}
    arguments["files"].append(new_file)
    expected = ai_assistant_host.compile_changeset_tool_call(
        session_id=session_id, tool_name="write",
        arguments=dict(arguments, files=[dict(update, base_revision_id=revision_id), new_file]),
    )

    actual = ai_assistant_host.compile_changeset_tool_call(
        session_id=session_id, tool_name="write", arguments=dict(arguments, base_revision_id=revision_id),
    )

    assert json.dumps(actual.operations) == json.dumps(expected.operations)
    assert [operation["operation_type"] for operation in actual.operations] == ["update_artifact", "create_artifact"]


def test_staged_output_does_not_inherit_top_level_revision(write_call):
    session_id, revision_id, arguments = write_call
    path = "outputs/generated.txt"
    staged = _shell_staged_output(session_id, path=path, content=b"Generated content")
    arguments["files"].append({"path": path, "staged_output_id": staged["staged_output_id"]})
    arguments["base_revision_id"] = revision_id

    actual = ai_assistant_host.compile_changeset_tool_call(
        session_id=session_id, tool_name="write", arguments=arguments,
    )

    update, promote = actual.operations
    assert update["base_revision_id"] == revision_id
    assert promote["operation_type"] == "promote_staged_output"
    assert promote["base_revision_id"] is None
    assert promote["operation_payload"]["staged_output_id"] == staged["staged_output_id"]


def test_write_invocation_preserves_top_level_revision_as_sent(client, candidate_headers, monkeypatch, write_call):
    session_id, revision_id, arguments = write_call
    new_path = "outputs/new.md"
    arguments["files"].append({"path": new_path, "content": "New file"})
    arguments["base_revision_id"] = revision_id
    request_id = _post_message(client, candidate_headers, session_id, "Update the file.")
    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", lambda **_: {
        "choices": [{"message": {"tool_calls": [{
            "id": "call_write",
            "type": "function",
            "function": {"name": "write", "arguments": json.dumps(arguments)},
        }]}}],
    })
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers, json={"request_message_id": request_id},
    )

    assert response.status_code == 201, response.text
    assert response.json()["changeset"]["status"] == "applied"
    artifacts = {artifact_path(artifact): artifact for artifact in workspace_service.list_artifacts(session_id)}
    assert artifacts["outputs/kickoff_email.md"]["latest_revision"]["content"] == "After"
    assert artifacts[new_path]["latest_revision"]["content"] == "New file"
    invocation, = store.candidate_workspace_tool_invocations.values_where(session_id=session_id, tool_name="write")
    assert invocation["arguments"] == arguments
