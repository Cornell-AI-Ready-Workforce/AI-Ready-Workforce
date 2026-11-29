import base64
from copy import deepcopy
import hashlib
from pathlib import Path

import pytest

from helpers import create_frozen_session
from app.services import ai_assistant_tools
from app.services.assistant_read_truncation import _truncate_read_result
from app.services.ai_assistant_tools import AssistantToolError, ai_assistant_host
from app.services.candidate_workspace import workspace_service
from stored_artifacts import stored_artifact
from app.services.assistant_read_truncation import (
    MAX_ASSISTANT_TOOL_RESULT_BYTES,
)
from app.content.document_compilation import compile_document_v1
from app.content.candidate_workspace_identity import canonical_tool_result
from app.repositories.runtime import session_repository
from app.services.session_executor import (
    ExecutionActor,
    ShellExecutionError,
)
from app.repositories.store import store


def _session() -> str:
    session = create_frozen_session(
        task_prompt="Investigate the retention drop and prepare a memo.",
        policy={
            "raw_content_opt_in": True,
            "assistant_mode": "assessment_ai_assisted",
        },
    )
    return str(session.id)


def test_deck_grep_and_shell_use_markdown_but_read_keeps_html(client, monkeypatch):
    session_id = _session()
    raw = (Path(__file__).resolve().parents[1] / 'fixtures/deck_v1/sample.html').read_text()
    artifact = workspace_service.create_artifact(
        session_id=session_id, artifact_type='html', title='workforce.html',
        content=raw, created_by_actor='assistant', status='active',
        metadata={'path': 'workforce.html', 'content_mode': 'deck_html_v1'},
    )
    read = ai_assistant_host.handle_tool_call(
        session_id=session_id, tool_name='read', arguments={'artifact_id': artifact['artifact_id']},
        attached_source_ids=frozenset(),
    )
    assert read['content'] == raw
    matches = ai_assistant_host.handle_tool_call(
        session_id=session_id, tool_name='grep', arguments={'query': 'Net change'},
        attached_source_ids=frozenset(),
    )
    assert [match['line'] for match in matches['matches']] == [
        '- Net change: +21 FTE since 30 June (58 hires, 37 exits)',
    ]

    captured = {}

    class FakeDockerExecutor:
        runtime_backend = 'docker'

        def run_shell(self, request):
            captured['files'] = request.workspace_files
            return {'ok': True, 'exit_code': 0, 'generated_files': []}

    monkeypatch.setattr(ai_assistant_tools, 'get_session_executor', lambda: FakeDockerExecutor())
    ai_assistant_host.handle_tool_call(
        session_id=session_id, tool_name='shell', arguments={'command': 'cat workforce.html'},
        attached_source_ids=frozenset(),
    )
    assert len(captured['files']) == 1
    snapshot = captured['files'][0]
    assert snapshot.path == 'workforce.html'
    assert b'## Slide 1: Q3 workforce plan' in snapshot.content
    assert b'<' not in snapshot.content


def test_ai_assistant_host_exposes_only_aiw_workspace_tools(client):
    tool_names = ai_assistant_host.allowed_tool_names()

    assert tool_names == {
        "glob",
        "grep",
        "read",
        "read_visible_context",
        "shell",
        "stage_output",
        "log_evidence",
    }
    assert "filesystem" not in tool_names
    assert "plugin" not in tool_names
    assert "mcp" not in tool_names


@pytest.mark.parametrize("tool_name", ["write", "prepare_changeset"])
def test_host_dispatcher_rejects_removed_mutation_tools(client, tool_name):
    with pytest.raises(AssistantToolError, match=f"^tool_not_allowed:{tool_name}$"):
        ai_assistant_host.handle_tool_call(session_id=_session(), tool_name=tool_name, arguments={})


def test_read_glob_and_grep_are_scoped_to_visible_workspace_artifacts(client):
    session_id = _session()
    source = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="source_material",
        title="Evidence notes.md",
        content="Retention fell by 8 points.\nPaid search remained stable.",
        created_by_actor="system",
        status="source",
        metadata={"path": "sources/research/evidence-notes.md"},
    )
    workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="memo",
        title="Candidate memo.md",
        content="Draft recommendation",
        created_by_actor="candidate",
        metadata={"path": "outputs/candidate-memo.md"},
    )
    other_session_id = _session()
    workspace_service.create_artifact(
        session_id=other_session_id,
        artifact_type="source_material",
        title="Private evidence.md",
        content="Retention fell by 99 points.",
        created_by_actor="system",
        status="source",
        metadata={"path": "sources/private-evidence.md"},
    )

    globbed = ai_assistant_host.handle_tool_call(
        session_id=session_id,
        tool_name="glob",
        arguments={"pattern": "sources/**/*.md"},
    )
    read = ai_assistant_host.handle_tool_call(
        session_id=session_id,
        tool_name="read",
        arguments={"artifact_id": source["artifact_id"]},
        attached_source_ids=frozenset({source["artifact_id"]}),
    )
    matches = ai_assistant_host.handle_tool_call(
        session_id=session_id,
        tool_name="grep",
        arguments={"query": "retention fell", "path_pattern": "sources/**/*.md"},
        attached_source_ids=frozenset({source["artifact_id"]}),
    )

    assert globbed == {
        "matches": [
            {
                "artifact_id": source["artifact_id"],
                "artifact_type": "source_material",
                "path": "sources/research/evidence-notes.md",
                "status": "source",
                "title": "Evidence notes.md",
            }
        ]
    }
    assert read["artifact_id"] == source["artifact_id"]
    assert read["path"] == "sources/research/evidence-notes.md"
    assert read["content"] == "Retention fell by 8 points.\nPaid search remained stable."
    assert matches == {
        "matches": [
            {
                "artifact_id": source["artifact_id"],
                "line": "Retention fell by 8 points.",
                "line_number": 1,
                "path": "sources/research/evidence-notes.md",
            }
        ]
    }
    assert "Private evidence" not in str(globbed)
    assert "99 points" not in str(matches)


def test_read_rejects_host_paths_and_cross_session_artifacts(client):
    session_id = _session()
    other_session_id = _session()
    other = workspace_service.create_artifact(
        session_id=other_session_id,
        artifact_type="memo",
        title="Other memo",
        content="Not visible",
        created_by_actor="candidate",
    )

    with pytest.raises(AssistantToolError, match="artifact_not_visible"):
        ai_assistant_host.handle_tool_call(
            session_id=session_id,
            tool_name="read",
            arguments={"artifact_id": other["artifact_id"]},
            attached_source_ids=frozenset(),
        )

    for arguments in (
        {},
        {"artifact_id": other["artifact_id"], "path": "outputs/other-memo.md"},
        {"path": "/etc/passwd"},
        {"path": "sources/../private.md"},
        {"path": "x" * 257},
    ):
        with pytest.raises(AssistantToolError, match="artifact_selector_invalid"):
            ai_assistant_host.handle_tool_call(
                session_id=session_id,
                tool_name="read",
                arguments=arguments,
                attached_source_ids=frozenset(),
            )


def test_read_returns_full_markdown_when_oversized_document_projection_fits():
    markdown = "# Brief\n\n" + "\n\n".join(
        f"Section {index}: Montréal and 東京." + " x" * 65 for index in range(250)
    )
    document = compile_document_v1(
        markdown,
        presentation_type="document",
        material_id="brief",
    )
    result = {"path": "outputs/brief.md", "revision_id": "rev-1", "content": document}
    expected = {**result, "content": markdown}
    assert len(canonical_tool_result(result).encode("utf-8")) > 64_000
    assert len(canonical_tool_result(expected).encode("utf-8")) <= 64_000

    actual = _truncate_read_result(result)

    assert actual == expected
    assert "truncated" not in actual


@pytest.mark.parametrize("content_kind", ["document_v1", "text"])
def test_read_truncates_oversized_content_at_text_boundary(client, content_kind):
    session_id = _session()
    markdown = "# Working Session Plan\n\n" + "\n".join(
        f"- Section {index}: coordinate Montréal and 東京 logistics " + ("🙂" * 80) for index in range(180)
    )
    content = markdown
    if content_kind == "document_v1":
        content = compile_document_v1(
            markdown,
            presentation_type="document",
            material_id="working-session-plan",
        )
    assert len(markdown.encode("utf-8")) > 64_000
    artifact = stored_artifact(
        session_id=session_id,
        artifact_type="document" if content_kind == "document_v1" else "markdown",
        title="Working Session Plan",
        content=content,
        created_by_actor="candidate",
        metadata={"path": "outputs/working_session_plan.md"},
    )

    result = ai_assistant_host.handle_tool_call(
        session_id=session_id,
        tool_name="read",
        arguments={"artifact_id": artifact["artifact_id"]},
        attached_source_ids=frozenset(),
    )

    assert len(canonical_tool_result(result).encode("utf-8")) < 64_000
    assert result["truncated"] is True
    assert set(result["truncation"]) == {
        "content_bytes_returned",
        "content_bytes_total",
        "notice",
    }
    assert result["truncation"]["content_bytes_returned"] < (
        result["truncation"]["content_bytes_total"]
    )
    assert result["content"].endswith(
        result["truncation"]["notice"]
    )
    assert "�" not in result["content"]
    result["content"].encode("utf-8").decode("utf-8")
    prefix = result["content"].removesuffix(result["truncation"]["notice"])
    assert markdown.startswith(prefix)
    assert prefix.endswith("\n")
    assert result["truncation"]["content_bytes_returned"] == len(prefix.encode("utf-8"))
    assert result["truncation"]["content_bytes_total"] == len(markdown.encode("utf-8"))


def test_grep_truncates_oversized_content_matches(client):
    session_id = _session()
    source = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="source_material",
        title="Large evidence.md",
        content="\n".join(
            f"matching evidence {index} " + ("界" * 500)
            for index in range(100)
        ),
        created_by_actor="system",
        status="source",
        metadata={"path": "sources/large-evidence.md"},
    )

    result = ai_assistant_host.handle_tool_call(
        session_id=session_id,
        tool_name="grep",
        arguments={"query": "matching evidence", "max_results": 100},
        attached_source_ids=frozenset({source["artifact_id"]}),
    )

    assert len(canonical_tool_result(result).encode("utf-8")) < (
        MAX_ASSISTANT_TOOL_RESULT_BYTES
    )
    assert result["truncated"] is True
    assert set(result["truncation"]) == {
        "content_bytes_returned",
        "content_bytes_total",
        "notice",
    }
    assert len(result["matches"]) < 100
    assert result["truncation"]["notice"].startswith("[Content truncated at ")


def test_read_visible_context_returns_candidate_workspace_only(client):
    session_id = _session()
    artifact = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="memo",
        title="Candidate memo",
        content="Candidate draft",
        created_by_actor="candidate",
    )
    workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="source_material",
        title="Read-only source",
        content="Source packet",
        created_by_actor="system",
        status="read_only",
    )
    other_session_id = _session()
    workspace_service.create_artifact(
        session_id=other_session_id,
        artifact_type="memo",
        title="Other memo",
        content="Should not be visible",
        created_by_actor="candidate",
    )

    result = ai_assistant_host.handle_tool_call(
        session_id=session_id,
        tool_name="read_visible_context",
        arguments={},
    )

    assert result["session"]["session_id"] == session_id
    assert result["session"]["task_prompt"] == "Investigate the retention drop and prepare a memo."
    assert [item["artifact_id"] for item in result["artifacts"]] == [
        artifact["artifact_id"],
        next(
            item["artifact_id"]
            for item in workspace_service.list_artifacts(session_id)
            if item["title"] == "Read-only source"
        ),
    ]
    assert "Other memo" not in str(result)
    assert result["active_changeset"] is None


def test_stage_output_is_isolated_until_changeset_promotion(client):
    session_id = _session()

    staged = ai_assistant_host.handle_tool_call(
        session_id=session_id,
        tool_name="stage_output",
        arguments={
            "output_type": "analysis_note",
            "content": {"finding": "Paid channel retention is down."},
            "metadata": {"source": "assistant"},
        },
    )

    assert staged["status"] == "staged"
    assert staged["created_by_actor"] == "assistant"
    assert workspace_service.list_artifacts(session_id) == []
    assert [event["event_type"] for event in session_repository.list_events(session_id)] == [
        "assistant_output_staged",
    ]


def test_shell_returns_validated_generated_files_without_persisting_them(
    client,
    monkeypatch,
):
    session_id = _session()
    source = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="source_material",
        title="Input.txt",
        content="source material\n",
        created_by_actor="system",
        status="source",
        metadata={"path": "sources/input.txt"},
    )
    before = deepcopy(workspace_service.list_artifacts(session_id))
    generated = b"draft report\n"
    generated_digest = hashlib.sha256(generated).hexdigest()
    captured = {}

    class FakeDockerExecutor:
        runtime_backend = "docker"

        def run_shell(self, request):
            captured["request"] = request
            return {
                "ok": True,
                "exit_code": 0,
                "stdout": "done\n",
                "stderr": "",
                "stdout_truncated": False,
                "stderr_truncated": False,
                "generated_files": [
                    {
                        "path": "reports/draft.txt",
                        "content_base64": base64.b64encode(generated).decode("ascii"),
                        "size_bytes": len(generated),
                        "sha256": generated_digest,
                    }
                ],
                "error": None,
                "runtime_ms": 12,
                "runtime_backend": "docker",
            }

    monkeypatch.setattr(ai_assistant_tools, "get_session_executor", lambda: FakeDockerExecutor())

    result = ai_assistant_host.handle_tool_call(
        session_id=session_id,
        tool_name="shell",
        arguments={"command": "cat /workspace/sources/input.txt > reports/draft.txt"},
        attached_source_ids=frozenset({source["artifact_id"]}),
    )

    request = captured["request"]
    assert request.actor == ExecutionActor(actor_type="ai_assistant", actor_id="ai_assistant")
    assert [(item.path, item.content) for item in request.workspace_files] == [
        ("sources/input.txt", b"source material\n")
    ]
    assert result["runtime_backend"] == "docker"
    assert result["generated_file_count"] == 1
    assert result["generated_files"] == [
        {
            "path": "reports/draft.txt",
            "content_base64": base64.b64encode(generated).decode("ascii"),
            "size_bytes": len(generated),
            "sha256": generated_digest,
        }
    ]
    assert list(store.candidate_workspace_staged_outputs.values()) == []
    assert workspace_service.list_artifacts(session_id) == before
    assert workspace_service.get_artifact(source["artifact_id"])["latest_revision"]["content"] == "source material\n"


def test_shell_fails_closed_when_configured_executor_is_not_docker(client, monkeypatch):
    session_id = _session()

    class FakeLocalExecutor:
        runtime_backend = "local_subprocess"

        def run_shell(self, request):
            pytest.fail("shell must not fall back to a host subprocess")

    monkeypatch.setattr(ai_assistant_tools, "get_session_executor", lambda: FakeLocalExecutor())

    with pytest.raises(AssistantToolError, match="^shell_executor_docker_required$"):
        ai_assistant_host.handle_tool_call(
            session_id=session_id,
            tool_name="shell",
            arguments={"command": "printf forbidden"},
            attached_source_ids=frozenset(),
        )


def test_shell_normalizes_executor_failures(client, monkeypatch):
    session_id = _session()

    class MissingDockerExecutor:
        runtime_backend = "docker"

        def run_shell(self, request):
            raise ShellExecutionError("shell_executor_docker_unavailable")

    monkeypatch.setattr(ai_assistant_tools, "get_session_executor", lambda: MissingDockerExecutor())

    with pytest.raises(AssistantToolError, match="^shell_executor_docker_unavailable$"):
        ai_assistant_host.handle_tool_call(
            session_id=session_id,
            tool_name="shell",
            arguments={"command": "printf unavailable"},
            attached_source_ids=frozenset(),
        )


def test_log_evidence_accepts_only_structured_assistant_events(client):
    session_id = _session()

    logged = ai_assistant_host.handle_tool_call(
        session_id=session_id,
        tool_name="log_evidence",
        arguments={
            "event_type": "assistant_changeset_prepared",
            "payload": {"changeset_id": "changeset-1", "operation_count": 1},
        },
    )

    assert logged == {"accepted": 1}
    event = session_repository.list_events(session_id)[0]
    assert event["event_type"] == "assistant_changeset_prepared"
    assert event["payload"]["actor_type"] == "assistant"

    with pytest.raises(AssistantToolError, match="event_type_not_allowed"):
        ai_assistant_host.handle_tool_call(
            session_id=session_id,
            tool_name="log_evidence",
            arguments={"event_type": "assistant_message", "payload": {}},
        )


def test_unknown_ai_assistant_tool_fails_explicitly(client):
    session_id = _session()

    with pytest.raises(AssistantToolError, match="tool_not_allowed"):
        ai_assistant_host.handle_tool_call(
            session_id=session_id,
            tool_name="network_fetch",
            arguments={"command": "pwd"},
        )


def test_grep_matches_document_artifacts_as_markdown_lines(client):
    session_id = _session()
    memo = stored_artifact(
        session_id=session_id,
        artifact_type="memo",
        title="Decision memo.md",
        content=compile_document_v1(
            "# Decision memo\n\nRefund **A-12** today.",
            presentation_type="document",
            material_id="memo",
        ),
        created_by_actor="candidate",
        metadata={"path": "outputs/decision-memo.md"},
    )

    matches = ai_assistant_host.handle_tool_call(
        session_id=session_id,
        tool_name="grep",
        arguments={"query": "a-12"},
        attached_source_ids=frozenset(),
    )

    assert matches["matches"] == [
        {
            "artifact_id": memo["artifact_id"],
            "line": "Refund **A-12** today.",
            "line_number": 3,
            "path": "outputs/decision-memo.md",
        }
    ]
