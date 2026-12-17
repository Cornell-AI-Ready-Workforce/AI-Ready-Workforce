"""The Assistant reads only the sources attached so far in the conversation (L346, L531)."""

import json

import pytest

from app.providers.registry import invalidate_tenant_provider_cache
from app.services.ai_assistant_tools import AssistantToolError, ai_assistant_host
from app.services.workspace_source_attachments import attached_source_ids
from workspace_turn_helpers import _source_pack_session

ALPHA, BETA = "Alpha attached marker 5521.", "Beta unattached marker 7734."


def _sources(seeded: list[dict]) -> tuple[dict, dict]:
    alpha, beta = (artifact for artifact in seeded if artifact["status"] == "source")
    return alpha, beta


def _send(client, headers, session_id, body, attached=(), metadata=None) -> str:
    response = client.post(f"/v1/sessions/{session_id}/workspace/messages", headers=headers,
                           json={"body": body, "attached_artifact_ids": list(attached), "metadata": metadata or {}})
    assert response.status_code == 201, response.text
    return response.json()["message_id"]


def _turn(client, headers, session_id, message_id):
    response = client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=headers,
                           json={"request_message_id": message_id})
    assert response.status_code == 201, response.text
    return response.json()


def _model(monkeypatch, *steps):
    """Each step is a tool call (name, arguments) or reply text; the last step repeats."""
    calls: list[dict] = []

    def completion(**kwargs):
        calls.append(kwargs)
        step = steps[min(len(calls), len(steps)) - 1]
        if isinstance(step, str):
            return {"choices": [{"message": {"content": step}}]}
        return {"choices": [{"message": {"content": None, "tool_calls": [{
            "id": f"call_{len(calls)}", "type": "function",
            "function": {"name": step[0], "arguments": json.dumps(step[1])}}]}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")
    return calls


def _manifest(prompt: str) -> dict[str, bool | None]:
    workspace = json.loads(prompt.split("Visible workspace context JSON:\n", 1)[1])
    return {artifact["path"]: artifact.get("attached") for artifact in workspace["artifacts"]}


def test_turn_preloads_only_attached_sources_and_keeps_them_for_later_turns(client, candidate_headers, monkeypatch):
    session_id, seeded = _source_pack_session([ALPHA, BETA])
    alpha, beta = _sources(seeded)
    calls = _model(monkeypatch, "Done.")

    _turn(client, candidate_headers, session_id, _send(client, candidate_headers, session_id, "Use it.", [alpha["artifact_id"]]))
    _turn(client, candidate_headers, session_id, _send(client, candidate_headers, session_id, "And now?"))

    for call in calls:
        prompt = call["messages"][0]["content"]
        assert ALPHA in prompt and BETA not in prompt
        manifest = _manifest(prompt)
        assert manifest["sources/latency-source-1.md"] is True
        assert manifest["sources/latency-source-2.md"] is False
        assert {value for path, value in manifest.items() if not path.startswith("sources/")} == {None}


def test_read_of_an_unattached_source_returns_an_error_the_model_can_act_on(client, candidate_headers, monkeypatch):
    session_id, seeded = _source_pack_session([ALPHA, BETA])
    alpha, beta = _sources(seeded)
    calls = _model(monkeypatch, ("read", {"path": "sources/latency-source-2.md"}), "Please attach it.")

    _turn(client, candidate_headers, session_id, _send(client, candidate_headers, session_id, "Compare.", [alpha["artifact_id"]]))

    assert json.loads(calls[1]["messages"][-1]["content"]) == {
        "ok": False, "error_code": "source_not_attached",
        "message": "sources/latency-source-2.md is not attached. Name it, ask the participant to attach it, "
                   "and answer from the attached sources.",
    }
    assert all(BETA not in json.dumps(call["messages"]) for call in calls)


def test_grep_and_shell_skip_unattached_sources_and_glob_lists_them(monkeypatch):
    session_id, seeded = _source_pack_session([ALPHA, BETA])
    alpha, beta = _sources(seeded)
    attached = frozenset({alpha["artifact_id"]})
    staged: list = []

    class Executor:
        runtime_backend = "docker"

        def run_shell(self, request):
            staged.extend(file.path for file in request.workspace_files)
            return {"ok": True, "exit_code": 0, "generated_files": []}

    monkeypatch.setattr("app.services.ai_assistant_tools.get_session_executor", Executor)

    def call(tool, arguments):
        return ai_assistant_host.handle_tool_call(
            session_id=session_id, tool_name=tool, arguments=arguments, attached_source_ids=attached)

    grep = call("grep", {"query": "marker"})
    call("shell", {"command": "ls"})
    glob = call("glob", {"pattern": "sources/*"})

    assert [match["artifact_id"] for match in grep["matches"]] == [alpha["artifact_id"]]
    assert "sources/latency-source-1.md" in staged and "sources/latency-source-2.md" not in staged
    assert {match["artifact_id"] for match in glob["matches"]} >= {alpha["artifact_id"], beta["artifact_id"]}


@pytest.mark.parametrize("tool, arguments", [("read", {"path": "sources/latency-source-1.md"}),
                                             ("grep", {"query": "marker"}), ("shell", {"command": "ls"})])
def test_read_grep_and_shell_refuse_a_call_without_the_attached_set(tool, arguments):
    session_id, _seeded = _source_pack_session([ALPHA, BETA])

    with pytest.raises(AssistantToolError, match="^attached_source_ids_required$"):
        ai_assistant_host.handle_tool_call(session_id=session_id, tool_name=tool, arguments=arguments)


def test_prior_read_of_a_source_that_is_not_attached_is_not_carried(client, candidate_headers, monkeypatch):
    session_id, seeded = _source_pack_session([ALPHA, BETA])
    alpha, beta = _sources(seeded)
    # A read recorded before attachments existed: the first turn could read every source.
    monkeypatch.setattr("app.services.candidate_workspace_turn.loop.attached_source_ids",
                        lambda *_args, **_kwargs: frozenset({alpha["artifact_id"], beta["artifact_id"]}))
    calls = _model(monkeypatch, ("read", {"artifact_id": beta["artifact_id"]}), "Read.")
    _turn(client, candidate_headers, session_id, _send(client, candidate_headers, session_id, "Read.", [alpha["artifact_id"]]))
    assert BETA in calls[1]["messages"][-1]["content"]
    monkeypatch.setattr("app.services.candidate_workspace_turn.loop.attached_source_ids", attached_source_ids)
    later = _model(monkeypatch, "Done.")

    _turn(client, candidate_headers, session_id, _send(client, candidate_headers, session_id, "Again."))

    assert ALPHA in later[0]["messages"][0]["content"]
    assert BETA not in later[0]["messages"][0]["content"]


def test_an_open_source_is_named_to_the_model_only_when_attached(client, candidate_headers, monkeypatch):
    session_id, seeded = _source_pack_session([ALPHA, BETA])
    alpha, beta = _sources(seeded)
    calls = _model(monkeypatch, "Done.")

    for path in ("sources/latency-source-2.md", "sources/latency-source-1.md"):
        message_id = _send(client, candidate_headers, session_id, "This one.", [alpha["artifact_id"]],
                           metadata={"open_artifact_path": path})
        _turn(client, candidate_headers, session_id, message_id)

    assert "currently has sources/latency-source-2.md open" not in calls[0]["messages"][0]["content"]
    assert "currently has sources/latency-source-1.md open" in calls[1]["messages"][0]["content"]


def test_generic_read_group_is_one_exchange_and_carries_only_authorized_files(client, candidate_headers, monkeypatch):
    from app.content.candidate_workspace_identity import tool_result_sha256
    from app.repositories.store import store
    from app.services.candidate_workspace import artifact_path, workspace_service
    from test_assistant_persona_v3 import _v3_session

    session_id = str(_v3_session(source_text=BETA).id)
    source = next(a for a in workspace_service.list_artifacts(session_id) if a["status"] == "source")
    outputs = [workspace_service.create_artifact(
        session_id=session_id, artifact_type="md", title=path, content=body,
        created_by_actor="candidate", metadata={"path": path},
    ) for path, body in [("outputs/a.md", "First marker 118"), ("outputs/b.md", "Second marker 221")]]
    paths = [artifact_path(a) for a in [*outputs, source]]
    calls = _model(monkeypatch, ("read", {"paths": paths}), "Read.")
    _turn(client, candidate_headers, session_id, _send(client, candidate_headers, session_id, "Compare."))

    assert len(calls) == 2
    read = next(t["function"] for t in calls[0]["tools"] if t["function"]["name"] == "read")
    assert "paths" in read["parameters"]["properties"]
    exchange = calls[1]["messages"][-1]
    assert exchange["role"] == "tool" and exchange["tool_call_id"] == "call_1"
    result = json.loads(exchange["content"])
    assert [f["path"] for f in result["files"]] == paths
    assert [f["revision_id"] for f in result["files"][:2]] == [a["latest_revision_id"] for a in outputs]
    assert result["files"][2]["error_code"] == "source_not_attached"
    [receipt] = store.candidate_workspace_tool_invocations.values_where(
        tenant_id="tenant_a", session_id=session_id, tool_name="read", status="completed",
    )
    assert receipt["result"] == result and receipt["result_sha256"] == tool_result_sha256(result)

    _turn(client, candidate_headers, session_id, _send(client, candidate_headers, session_id, "Again."))
    later = json.dumps(calls[2]["messages"])
    assert "First marker 118" in later and "Second marker 221" in later
    assert "source_not_attached" not in later
    assert all(BETA not in json.dumps(call["messages"]) for call in calls)
