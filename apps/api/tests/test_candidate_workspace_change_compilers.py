import base64
import hashlib
from copy import deepcopy

from sqlalchemy import event
from sqlalchemy.exc import OperationalError
import pytest

from helpers import create_frozen_session
from workspace_helpers import complete_workspace_changeset
from app.services.candidate_workspace_tool_invocations import CandidateWorkspaceToolInvocationError
from app.db.session import engine
from app.services.ai_assistant_tools import AssistantToolError, ai_assistant_host
from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import session_repository
from app.repositories.store import store


def _compile_tool(*, session_id, tool_name, arguments):
    compiled = ai_assistant_host.compile_changeset_tool_call(
        session_id=session_id, tool_name=tool_name, arguments=arguments,
    )
    return {
        "session_id": session_id, "summary": compiled.summary,
        "rationale": compiled.rationale, "operations": list(compiled.operations),
        "supersede_pending": compiled.supersede_pending,
    }


def _session() -> str:
    session = create_frozen_session(
        policy={"raw_content_opt_in": True, "assistant_mode": "assessment_ai_assisted"},
        status="active",
    )
    return str(session.id)


def _text_artifact(
    session_id: str,
    *,
    path: str,
    content: str,
    title: str,
) -> dict:
    return workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="text",
        title=title,
        content=content,
        created_by_actor="candidate",
        metadata={"path": path, "source": "candidate"},
    )






def _shell_staged_output(
    session_id: str,
    *,
    path: str,
    content: bytes,
) -> dict:
    return workspace_service.create_staged_output(
        session_id=session_id,
        output_type="assistant_shell_file",
        content={
            "encoding": "base64",
            "data": base64.b64encode(content).decode("ascii"),
        },
        created_by_actor="ai_assistant",
        metadata={
            "path": path,
            "sha256": hashlib.sha256(content).hexdigest(),
            "size_bytes": len(content),
            "source_tool": "shell",
        },
    )


def test_write_file_entry_still_rejects_other_unknown_keys(client):
    session_id = _session()

    with pytest.raises(AssistantToolError, match="^write_file_invalid$"):
        ai_assistant_host.compile_changeset_tool_call(
            session_id=session_id,
            tool_name="write",
            arguments={
                "summary": "Add memo",
                "rationale": "Prepare the requested deliverable.",
                "files": [
                    {
                        "path": "outputs/memo.md",
                        "content": "Final memo\n",
                        "artifact_type": "text",
                        "mode": "overwrite",
                    }
                ],
            },
        )


@pytest.mark.parametrize(
    ("unknown_key_target", "error_code"),
    [("file", "patch_file_invalid"), ("hunk", "patch_hunk_invalid")],
)
def test_patch_entries_still_reject_other_unknown_keys(
    client,
    unknown_key_target,
    error_code,
):
    session_id = _session()
    memo = _text_artifact(
        session_id,
        path="outputs/memo.md",
        content="Draft memo\n",
        title="Memo",
    )
    arguments = {
        "summary": "Finish memo",
        "rationale": "Prepare the requested revision for approval.",
        "files": [
            {
                "path": "outputs/memo.md",
                "base_revision_id": memo["latest_revision_id"],
                "hunks": [{"old_text": "Draft", "new_text": "Final"}],
            }
        ],
    }
    entry = arguments["files"][0] if unknown_key_target == "file" else arguments["files"][0]["hunks"][0]
    entry["mode"] = "overwrite"

    with pytest.raises(AssistantToolError, match=f"^{error_code}$"):
        ai_assistant_host.compile_changeset_tool_call(
            session_id=session_id,
            tool_name="patch",
            arguments=arguments,
        )


def test_edit_change_entry_still_rejects_other_unknown_keys(client):
    session_id = _session()
    memo = _text_artifact(
        session_id,
        path="outputs/memo.md",
        content="Draft memo\n",
        title="Memo",
    )

    with pytest.raises(AssistantToolError, match="^edit_change_invalid$"):
        ai_assistant_host.compile_changeset_tool_call(
            session_id=session_id,
            tool_name="edit",
            arguments={
                "summary": "Finish memo",
                "rationale": "Prepare the requested revision for approval.",
                "changes": [
                    {
                        "path": "outputs/memo.md",
                        "base_revision_id": memo["latest_revision_id"],
                        "old_text": "Draft",
                        "new_text": "Final",
                        "mode": "overwrite",
                    }
                ],
            },
        )


def test_patch_compiles_sequential_multi_file_hunks_before_atomic_effect(client):
    session_id = _session()
    memo = _text_artifact(
        session_id,
        path="outputs/memo.md",
        content="alpha beta\n",
        title="Memo",
    )
    notes = _text_artifact(
        session_id,
        path="outputs/notes.md",
        content="one two\n",
        title="Notes",
    )
    revision_ids_before = {
        item["revision_id"] for item in store.candidate_workspace_artifact_revisions.values()
    }

    changeset = _compile_tool(
        session_id=session_id,
        tool_name="patch",
        arguments={
            "summary": "Revise memo and notes",
            "rationale": "Apply the candidate-requested wording changes.",
            "supersede_pending": False,
            "files": [
                {
                    "path": "outputs/memo.md",
                    "base_revision_id": memo["latest_revision_id"],
                    "hunks": [
                        {"old_text": "alpha", "new_text": "alpha and gamma"},
                        {"old_text": "gamma beta", "new_text": "gamma delta"},
                    ],
                },
                {
                    "path": "outputs/notes.md",
                    "base_revision_id": notes["latest_revision_id"],
                    "hunks": [{"old_text": "one two", "new_text": "one, two, three"}],
                },
            ],
        },
    )

    assert [operation["operation_payload"]["content"] for operation in changeset["operations"]] == [
        "alpha and gamma delta\n",
        "one, two, three\n",
    ]
    assert changeset["operations"][0]["operation_payload"]["metadata"] == {
        "path": "outputs/memo.md",
        "source": "candidate",
    }
    assert workspace_service.get_artifact(memo["artifact_id"])["latest_revision_id"] == memo[
        "latest_revision_id"
    ]
    assert workspace_service.get_artifact(notes["artifact_id"])["latest_revision_id"] == notes[
        "latest_revision_id"
    ]
    assert {
        item["revision_id"] for item in store.candidate_workspace_artifact_revisions.values()
    } == revision_ids_before

    applied = complete_workspace_changeset(**changeset)

    assert applied["status"] == "applied"
    assert workspace_service.get_artifact(memo["artifact_id"])["latest_revision"]["content"] == (
        "alpha and gamma delta\n"
    )
    assert workspace_service.get_artifact(notes["artifact_id"])["latest_revision"]["content"] == (
        "one, two, three\n"
    )


def test_model_visible_patch_compilation_has_no_changeset_side_effect(client):
    session_id = _session()
    memo = _text_artifact(
        session_id,
        path="outputs/memo.md",
        content="Draft memo\n",
        title="Memo",
    )

    compiled = ai_assistant_host.compile_changeset_tool_call(
        session_id=session_id,
        tool_name="patch",
        arguments={
            "summary": "Finish memo",
            "rationale": "Prepare the requested revision for approval.",
            "files": [
                {
                    "path": "outputs/memo.md",
                    "base_revision_id": memo["latest_revision_id"],
                    "hunks": [
                        {"old_text": "Draft", "new_text": "Final"},
                    ],
                }
            ],
        },
    )

    assert compiled.summary == "Finish memo"
    assert compiled.operations[0]["operation_payload"]["content"] == "Final memo\n"
    assert not store.candidate_workspace_change_sets.values()








def test_edit_compiles_sequential_targeted_changes_and_replace_all_by_file(client):
    session_id = _session()
    memo = _text_artifact(
        session_id,
        path="outputs/memo.md",
        content="foo foo\nstatus: draft\n",
        title="Memo",
    )
    notes = _text_artifact(
        session_id,
        path="outputs/notes.md",
        content="owner: TBD\n",
        title="Notes",
    )
    revision_ids_before = {
        item["revision_id"] for item in store.candidate_workspace_artifact_revisions.values()
    }

    changeset = _compile_tool(
        session_id=session_id,
        tool_name="edit",
        arguments={
            "summary": "Finish memo and notes",
            "rationale": "Apply the reviewed targeted edits.",
            "supersede_pending": False,
            "changes": [
                {
                    "path": "outputs/memo.md",
                    "base_revision_id": memo["latest_revision_id"],
                    "old_text": "foo",
                    "new_text": "bar",
                    "replace_all": True,
                },
                {
                    "path": "outputs/memo.md",
                    "base_revision_id": memo["latest_revision_id"],
                    "old_text": "status: draft",
                    "new_text": "status: final",
                },
                {
                    "path": "outputs/notes.md",
                    "base_revision_id": notes["latest_revision_id"],
                    "old_text": "TBD",
                    "new_text": "Candidate",
                },
            ],
        },
    )

    assert [operation["operation_payload"]["content"] for operation in changeset["operations"]] == [
        "bar bar\nstatus: final\n",
        "owner: Candidate\n",
    ]
    assert workspace_service.get_artifact(memo["artifact_id"])["latest_revision_id"] == memo[
        "latest_revision_id"
    ]
    assert workspace_service.get_artifact(notes["artifact_id"])["latest_revision_id"] == notes[
        "latest_revision_id"
    ]
    assert {
        item["revision_id"] for item in store.candidate_workspace_artifact_revisions.values()
    } == revision_ids_before

    complete_workspace_changeset(**changeset)

    assert workspace_service.get_artifact(memo["artifact_id"])["latest_revision"]["content"] == (
        "bar bar\nstatus: final\n"
    )
    assert workspace_service.get_artifact(notes["artifact_id"])["latest_revision"]["content"] == (
        "owner: Candidate\n"
    )


def test_write_compiles_existing_replacement_and_new_file_before_atomic_effect(client):
    session_id = _session()
    memo = _text_artifact(
        session_id,
        path="outputs/memo.md",
        content="Draft memo\n",
        title="Memo",
    )
    revision_ids_before = {
        item["revision_id"] for item in store.candidate_workspace_artifact_revisions.values()
    }

    changeset = _compile_tool(
        session_id=session_id,
        tool_name="write",
        arguments={
            "summary": "Replace memo and add plan",
            "rationale": "Prepare the two reviewed deliverables for candidate approval.",
            "supersede_pending": False,
            "files": [
                {
                    "path": "outputs/memo.md",
                    "content": "Final memo\n",
                    "base_revision_id": memo["latest_revision_id"],
                },
                {
                    "path": "outputs/new-plan.md",
                    "content": "New plan\n",
                    "artifact_type": "plan",
                    "title": "New plan",
                },
            ],
        },
    )

    assert [operation["operation_type"] for operation in changeset["operations"]] == [
        "update_artifact",
        "create_artifact",
    ]
    assert changeset["operations"][1]["operation_payload"] == {
        "artifact_type": "plan",
        "title": "New plan",
        "content": "New plan\n",
        "metadata": {"path": "outputs/new-plan.md"},
    }
    assert [artifact["artifact_id"] for artifact in workspace_service.list_artifacts(session_id)] == [
        memo["artifact_id"]
    ]
    assert {
        item["revision_id"] for item in store.candidate_workspace_artifact_revisions.values()
    } == revision_ids_before

    applied = complete_workspace_changeset(**changeset)

    assert applied["status"] == "applied"
    artifacts_by_path = {
        artifact["latest_revision"]["metadata"]["path"]: artifact
        for artifact in workspace_service.list_artifacts(session_id)
    }
    assert artifacts_by_path["outputs/memo.md"]["latest_revision"]["content"] == "Final memo\n"
    created = artifacts_by_path["outputs/new-plan.md"]
    assert created["artifact_type"] == "plan"
    assert created["title"] == "New plan"
    assert created["latest_revision"]["content"] == "New plan\n"
    assert created["latest_revision"]["created_from_changeset_id"] == applied["changeset_id"]












@pytest.mark.parametrize("artifact_kind", ["text"])
def test_write_existing_artifact_still_rejects_artifact_type_mismatch(
    client,
    artifact_kind,
):
    session_id = _session()
    artifact = _text_artifact(session_id, path="outputs/memo.md", content="Draft memo\n", title="Memo")
    path, content = "outputs/memo.md", "Final memo\n"

    with pytest.raises(AssistantToolError, match="^existing_artifact_type_mismatch$"):
        ai_assistant_host.compile_changeset_tool_call(
            session_id=session_id,
            tool_name="write",
            arguments={
                "summary": "Revise the artifact",
                "rationale": "Prepare the requested revision for approval.",
                "files": [
                    {
                        "path": path,
                        "content": content,
                        "base_revision_id": artifact["latest_revision_id"],
                        "artifact_type": "spreadsheet",
                    }
                ],
            },
        )


def test_write_without_base_revision_pins_existing_file_to_current_head(client):
    session_id = _session()
    memo = _text_artifact(
        session_id,
        path="outputs/memo.md",
        content="Initial memo\n",
        title="Memo",
    )
    current = workspace_service.append_revision(
        artifact_id=memo["artifact_id"],
        base_revision_id=memo["latest_revision_id"],
        content="Current memo\n",
        created_by_actor="candidate",
        metadata={"path": "outputs/memo.md", "source": "candidate"},
    )

    compiled = ai_assistant_host.compile_changeset_tool_call(
        session_id=session_id,
        tool_name="write",
        arguments={
            "summary": "Finish memo",
            "rationale": "Prepare the requested revision for approval.",
            "files": [
                {
                    "path": "outputs/memo.md",
                    "content": "Final memo\n",
                }
            ],
        },
    )

    assert compiled.operations[0]["operation_type"] == "update_artifact"
    assert compiled.operations[0]["base_revision_id"] == current["latest_revision_id"]
    assert compiled.operations[0]["before_preview"] == "Current memo\n"
    assert compiled.operations[0]["operation_payload"]["content"] == "Final memo\n"


def test_write_with_present_bogus_base_revision_still_errors(client):
    session_id = _session()
    _text_artifact(
        session_id,
        path="outputs/memo.md",
        content="Current memo\n",
        title="Memo",
    )

    with pytest.raises(AssistantToolError, match="^stale_base_revision$"):
        ai_assistant_host.compile_changeset_tool_call(
            session_id=session_id,
            tool_name="write",
            arguments={
                "summary": "Finish memo",
                "rationale": "Prepare the requested revision for approval.",
                "files": [
                    {
                        "path": "outputs/memo.md",
                        "content": "Final memo\n",
                        "base_revision_id": "00000000-0000-0000-0000-000000000000",
                    }
                ],
            },
        )


@pytest.mark.parametrize(
    ("staged", "raw_type", "raw_title", "expected_type", "expected_title"),
    (
        pytest.param(False, "plan", " " + "P" * 255 + " ", "plan", "P" * 255, id="title_limit-inline"),
        pytest.param(True, " " + "a" * 64 + " ", "Plan", "a" * 64, "Plan", id="type_limit-staged"),
    ),
)
def test_write_trims_new_artifact_metadata_before_validation(
    client, staged, raw_type, raw_title, expected_type, expected_title,
):
    session_id = _session()
    source = {"content": "New plan\n"}
    if staged:
        output = _shell_staged_output(session_id, path="outputs/plan.md", content=b"New plan\n")
        source = {"staged_output_id": output["staged_output_id"]}
    compiled = ai_assistant_host.compile_changeset_tool_call(
        session_id=session_id,
        tool_name="write",
        arguments={
            "summary": "Add plan",
            "rationale": "Prepare the requested deliverable for approval.",
            "files": [{
                "path": "outputs/plan.md",
                "artifact_type": raw_type,
                "title": raw_title,
                **source,
            }],
        },
    )
    payload = compiled.operations[0]["operation_payload"]
    assert payload["artifact_type"] == expected_type
    assert payload["title"] == expected_title


def test_write_promotes_same_session_shell_output_in_the_effect_transaction(client):
    session_id = _session()
    generated = b"<h1>Review report</h1>\n"
    staged = _shell_staged_output(
        session_id,
        path="outputs/review.html",
        content=generated,
    )

    changeset = _compile_tool(
        session_id=session_id,
        tool_name="write",
        arguments={
            "summary": "Add generated review",
            "rationale": "Make the sandbox-generated report reviewable before promotion.",
            "supersede_pending": False,
            "files": [
                {
                    "path": "outputs/review.html",
                    "staged_output_id": staged["staged_output_id"],
                    "artifact_type": "html",
                    "title": "Review report",
                }
            ],
        },
    )

    assert workspace_service.list_artifacts(session_id) == []
    assert workspace_service.get_staged_output(staged["staged_output_id"])["status"] == "staged"
    operation = changeset["operations"][0]
    assert operation["operation_type"] == "promote_staged_output"
    assert operation["target_artifact_id"] is None
    assert operation["base_revision_id"] is None
    assert operation["operation_payload"] == {
        "staged_output_id": staged["staged_output_id"],
        "artifact_type": "html",
        "title": "Review report",
        "metadata": staged["metadata"],
    }

    applied = complete_workspace_changeset(**changeset)

    assert applied["status"] == "applied"
    assert workspace_service.get_staged_output(staged["staged_output_id"])["status"] == "promoted"
    artifact = workspace_service.list_artifacts(session_id)[0]
    assert artifact["artifact_type"] == "html"
    assert artifact["title"] == "Review report"
    assert artifact["latest_revision"]["content"] == staged["content"]
    assert artifact["latest_revision"]["metadata"] == staged["metadata"]


def test_patch_promotes_same_session_shell_output_in_the_effect_transaction(client):
    session_id = _session()
    staged = _shell_staged_output(
        session_id,
        path="outputs/review.html",
        content=b"<h1>Review report</h1>\n",
    )

    changeset = _compile_tool(
        session_id=session_id,
        tool_name="patch",
        arguments={
            "summary": "Add generated review",
            "rationale": "Make the sandbox-generated report reviewable before promotion.",
            "files": [
                {
                    "path": "outputs/review.html",
                    "staged_output_id": staged["staged_output_id"],
                    "artifact_type": "html",
                    "title": "Review report",
                }
            ],
        },
    )

    assert workspace_service.list_artifacts(session_id) == []
    assert changeset["operations"][0]["operation_type"] == "promote_staged_output"

    applied = complete_workspace_changeset(**changeset)

    assert applied["status"] == "applied"
    artifact = workspace_service.list_artifacts(session_id)[0]
    assert artifact["artifact_type"] == "html"
    assert artifact["latest_revision"]["content"] == staged["content"]


def test_staged_output_effect_rechecks_integrity_and_path_collision(client):
    integrity_session_id = _session()
    staged = _shell_staged_output(
        integrity_session_id,
        path="outputs/review.html",
        content=b"review\n",
    )
    integrity_changeset = _compile_tool(
        session_id=integrity_session_id,
        tool_name="write",
        arguments={
            "summary": "Add review",
            "rationale": "Promote the generated review after approval.",
            "files": [
                {
                    "path": "outputs/review.html",
                    "staged_output_id": staged["staged_output_id"],
                }
            ],
        },
    )
    store.candidate_workspace_staged_outputs[staged["staged_output_id"]] = {
        **staged,
        "content": {
            "encoding": "base64",
            "data": base64.b64encode(b"tampered\n").decode("ascii"),
        },
    }

    with pytest.raises(CandidateWorkspaceToolInvocationError, match="staged_output_integrity_changed"):
        complete_workspace_changeset(**integrity_changeset)
    assert workspace_service.list_artifacts(integrity_session_id) == []

    collision_session_id = _session()
    collision = _shell_staged_output(
        collision_session_id,
        path="outputs/review.html",
        content=b"review\n",
    )
    collision_changeset = _compile_tool(
        session_id=collision_session_id,
        tool_name="write",
        arguments={
            "summary": "Add review",
            "rationale": "Promote the generated review after approval.",
            "files": [
                {
                    "path": "outputs/review.html",
                    "staged_output_id": collision["staged_output_id"],
                }
            ],
        },
    )
    _text_artifact(
        collision_session_id,
        path="outputs/review.html",
        content="candidate version\n",
        title="Candidate review",
    )

    with pytest.raises(CandidateWorkspaceToolInvocationError, match="artifact_path_exists"):
        complete_workspace_changeset(**collision_changeset)
    artifacts = workspace_service.list_artifacts(collision_session_id)
    assert len(artifacts) == 1
    assert artifacts[0]["latest_revision"]["content"] == "candidate version\n"


@pytest.mark.parametrize(
    ("file_fields", "error_code"),
    [
        (
            {
                "content": "inline",
                "staged_output_id": "00000000-0000-0000-0000-000000000000",
            },
            "write_file_source_invalid",
        ),
        ({}, "write_file_source_invalid"),
        (
            {
                "staged_output_id": "00000000-0000-0000-0000-000000000000",
                "base_revision_id": "00000000-0000-0000-0000-000000000001",
            },
            "staged_output_base_revision_forbidden",
        ),
    ],
)
def test_write_rejects_mixed_or_revision_bound_staged_sources(
    client,
    file_fields,
    error_code,
):
    session_id = _session()

    with pytest.raises(AssistantToolError, match=f"^{error_code}$"):
        _compile_tool(
            session_id=session_id,
            tool_name="write",
            arguments={
                "summary": "Reject invalid source",
                "rationale": "Each file must have exactly one valid content source.",
                "files": [{"path": "outputs/review.html", **file_fields}],
            },
        )

    assert not store.candidate_workspace_change_sets.values()


@pytest.mark.parametrize(
    ("mutation", "error_code"),
    [
        (("created_by_actor", "candidate"), "staged_output_not_visible"),
        (("output_type", "analysis_note"), "staged_output_not_visible"),
        (("metadata.source_tool", "python"), "staged_output_metadata_invalid"),
        (("metadata.path", "outputs/other.html"), "staged_output_metadata_invalid"),
        (("metadata.sha256", "not-a-digest"), "staged_output_metadata_invalid"),
        (("metadata.size_bytes", True), "staged_output_metadata_invalid"),
        (("metadata.size_bytes", 999), "staged_output_integrity_invalid"),
        (("metadata.sha256", "0" * 64), "staged_output_integrity_invalid"),
        (("content.data", "not base64!"), "staged_output_integrity_invalid"),
        (("content.encoding", "utf-8"), "staged_output_integrity_invalid"),
    ],
)
def test_write_rejects_forged_staged_output_provenance_or_content(
    client,
    mutation,
    error_code,
):
    session_id = _session()
    staged = _shell_staged_output(
        session_id,
        path="outputs/review.html",
        content=b"review\n",
    )
    field, value = mutation
    forged = deepcopy(staged)
    target = forged
    parts = field.split(".")
    for part in parts[:-1]:
        target = target[part]
    target[parts[-1]] = value
    store.candidate_workspace_staged_outputs[staged["staged_output_id"]] = forged

    with pytest.raises(AssistantToolError, match=f"^{error_code}$"):
        _compile_tool(
            session_id=session_id,
            tool_name="write",
            arguments={
                "summary": "Reject forged output",
                "rationale": "Only intact shell outputs may be proposed.",
                "files": [
                    {
                        "path": "outputs/review.html",
                        "staged_output_id": staged["staged_output_id"],
                    }
                ],
            },
        )

    assert not store.candidate_workspace_change_sets.values()


def test_write_rejects_cross_session_consumed_and_path_colliding_staged_outputs(client):
    source_session_id = _session()
    cross_session_staged = _shell_staged_output(
        source_session_id,
        path="outputs/cross-session.html",
        content=b"cross session\n",
    )
    target_session_id = _session()

    with pytest.raises(AssistantToolError, match="^staged_output_not_visible$"):
        _compile_tool(
            session_id=target_session_id,
            tool_name="write",
            arguments={
                "summary": "Reject cross-session output",
                "rationale": "Staged outputs are session scoped.",
                "files": [
                    {
                        "path": "outputs/cross-session.html",
                        "staged_output_id": cross_session_staged["staged_output_id"],
                    }
                ],
            },
        )

    consumed_session_id = _session()
    consumed = _shell_staged_output(
        consumed_session_id,
        path="outputs/consumed.html",
        content=b"consumed\n",
    )
    store.candidate_workspace_staged_outputs[consumed["staged_output_id"]] = {
        **consumed,
        "status": "promoted",
    }
    with pytest.raises(AssistantToolError, match="^staged_output_not_staged$"):
        _compile_tool(
            session_id=consumed_session_id,
            tool_name="write",
            arguments={
                "summary": "Reject consumed output",
                "rationale": "A promoted output cannot be reused.",
                "files": [
                    {
                        "path": "outputs/consumed.html",
                        "staged_output_id": consumed["staged_output_id"],
                    }
                ],
            },
        )

    collision_session_id = _session()
    collision = _shell_staged_output(
        collision_session_id,
        path="outputs/existing.html",
        content=b"generated\n",
    )
    _text_artifact(
        collision_session_id,
        path="outputs/existing.html",
        content="candidate-owned\n",
        title="Existing",
    )
    with pytest.raises(AssistantToolError, match="^artifact_path_exists$"):
        _compile_tool(
            session_id=collision_session_id,
            tool_name="write",
            arguments={
                "summary": "Reject path collision",
                "rationale": "Promotion cannot replace a live artifact implicitly.",
                "files": [
                    {
                        "path": "outputs/existing.html",
                        "staged_output_id": collision["staged_output_id"],
                    }
                ],
            },
        )


def test_mixed_create_and_update_roll_back_when_second_operation_persistence_fails(client):
    session_id = _session()
    memo = _text_artifact(
        session_id,
        path="outputs/memo.md",
        content="Draft memo\n",
        title="Memo",
    )
    revision_ids_before = {
        item["revision_id"] for item in store.candidate_workspace_artifact_revisions.values()
    }
    changeset = _compile_tool(
        session_id=session_id,
        tool_name="write",
        arguments={
            "summary": "Add plan and replace memo",
            "rationale": "The mixed operation batch must remain atomic.",
            "supersede_pending": False,
            "files": [
                {
                    "path": "outputs/new-plan.md",
                    "content": "New plan\n",
                    "artifact_type": "plan",
                    "title": "New plan",
                },
                {
                    "path": "outputs/memo.md",
                    "content": "Final memo\n",
                    "base_revision_id": memo["latest_revision_id"],
                },
            ],
        },
    )

    def fail_update_persistence(
        _connection,
        _cursor,
        statement,
        parameters,
        _context,
        _executemany,
    ):
        if statement.lstrip().startswith("UPDATE candidate_workspace_artifacts"):
            raise OperationalError(
                statement,
                parameters,
                RuntimeError("injected_update_persistence_failure"),
            )

    event.listen(engine, "before_cursor_execute", fail_update_persistence)
    try:
        with pytest.raises(CandidateWorkspaceToolInvocationError, match="changeset_persistence_failed"):
            complete_workspace_changeset(**changeset)
    finally:
        event.remove(engine, "before_cursor_execute", fail_update_persistence)

    assert [artifact["artifact_id"] for artifact in workspace_service.list_artifacts(session_id)] == [
        memo["artifact_id"]
    ]
    reloaded_memo = workspace_service.get_artifact(memo["artifact_id"])
    assert reloaded_memo["latest_revision_id"] == memo["latest_revision_id"]
    assert reloaded_memo["latest_revision"]["content"] == "Draft memo\n"
    assert {
        item["revision_id"] for item in store.candidate_workspace_artifact_revisions.values()
    } == revision_ids_before
    assert not store.candidate_workspace_change_sets.values()
    assert session_repository.list_events(session_id) == []


@pytest.mark.parametrize(
    "path",
    [
        "/absolute.md",
        "../escape.md",
        "outputs/../escape.md",
        "outputs\\windows.md",
        "C:/drive.md",
        "outputs/*.md",
    ],
)
def test_compilers_reject_unsafe_or_pattern_paths(client, path):
    session_id = _session()

    with pytest.raises(AssistantToolError, match="artifact_path_invalid"):
        _compile_tool(
            session_id=session_id,
            tool_name="write",
            arguments={
                "summary": "Unsafe path",
                "rationale": "This must fail before creating a Change Set.",
                "supersede_pending": False,
                "files": [{"path": path, "content": "content"}],
            },
        )

    assert not store.candidate_workspace_change_sets.values()
    assert workspace_service.list_artifacts(session_id) == []


def test_patch_and_edit_reject_ambiguous_or_duplicate_replacements(client):
    session_id = _session()
    artifact = _text_artifact(
        session_id,
        path="outputs/repeated.md",
        content="same same\n",
        title="Repeated",
    )

    with pytest.raises(AssistantToolError, match="patch_hunk_ambiguous"):
        _compile_tool(
            session_id=session_id,
            tool_name="patch",
            arguments={
                "summary": "Ambiguous patch",
                "rationale": "Exact patching must identify one occurrence.",
                "files": [
                    {
                        "path": "outputs/repeated.md",
                        "base_revision_id": artifact["latest_revision_id"],
                        "hunks": [{"old_text": "same", "new_text": "different"}],
                    }
                ],
            },
        )

    with pytest.raises(AssistantToolError, match="edit_text_ambiguous"):
        _compile_tool(
            session_id=session_id,
            tool_name="edit",
            arguments={
                "summary": "Ambiguous edit",
                "rationale": "replace_all was not explicitly requested.",
                "changes": [
                    {
                        "path": "outputs/repeated.md",
                        "base_revision_id": artifact["latest_revision_id"],
                        "old_text": "same",
                        "new_text": "different",
                    }
                ],
            },
        )

    assert not store.candidate_workspace_change_sets.values()


def test_write_rejects_stale_noop_duplicate_and_new_file_base_revision(client):
    session_id = _session()
    artifact = _text_artifact(
        session_id,
        path="outputs/memo.md",
        content="Memo\n",
        title="Memo",
    )

    invalid_files = [
        (
            [
                {
                    "path": "outputs/memo.md",
                    "content": "Changed\n",
                    "base_revision_id": "00000000-0000-0000-0000-000000000000",
                }
            ],
            "stale_base_revision",
        ),
        (
            [
                {
                    "path": "outputs/memo.md",
                    "content": "Memo\n",
                    "base_revision_id": artifact["latest_revision_id"],
                }
            ],
            "write_file_no_op",
        ),
        (
            [
                {"path": "outputs/new.md", "content": "one"},
                {"path": "outputs/new.md", "content": "two"},
            ],
            "duplicate_artifact_path",
        ),
        (
            [
                {
                    "path": "outputs/new.md",
                    "content": "new",
                    "base_revision_id": None,
                }
            ],
            "new_artifact_base_revision_forbidden",
        ),
    ]
    for files, error_code in invalid_files:
        with pytest.raises(AssistantToolError, match=error_code):
            _compile_tool(
                session_id=session_id,
                tool_name="write",
                arguments={
                    "summary": "Invalid write",
                    "rationale": "This proposal must fail closed.",
                    "supersede_pending": False,
                    "files": files,
                },
            )

    assert not store.candidate_workspace_change_sets.values()


def test_write_create_fails_if_path_appears_after_compilation(client):
    session_id = _session()
    changeset = _compile_tool(
        session_id=session_id,
        tool_name="write",
        arguments={
            "summary": "Create plan",
            "rationale": "The path was absent when the proposal was compiled.",
            "supersede_pending": False,
            "files": [{"path": "outputs/plan.md", "content": "AI plan\n"}],
        },
    )
    raced = _text_artifact(
        session_id,
        path="outputs/plan.md",
        content="Candidate plan\n",
        title="Candidate plan",
    )

    with pytest.raises(CandidateWorkspaceToolInvocationError, match="artifact_path_exists"):
        complete_workspace_changeset(**changeset)
    artifacts = workspace_service.list_artifacts(session_id)
    assert [artifact["artifact_id"] for artifact in artifacts] == [raced["artifact_id"]]


def test_compiled_previews_are_bounded(client):
    session_id = _session()
    before = f"start-{'x' * 20_500}-end"
    artifact = _text_artifact(
        session_id,
        path="outputs/long.md",
        content=before,
        title="Long",
    )

    changeset = _compile_tool(
        session_id=session_id,
        tool_name="patch",
        arguments={
            "summary": "Bound previews",
            "rationale": "The full content stays in the operation payload only.",
            "files": [
                {
                    "path": "outputs/long.md",
                    "base_revision_id": artifact["latest_revision_id"],
                    "hunks": [{"old_text": "start-", "new_text": "begin-"}],
                }
            ],
        },
    )

    operation = changeset["operations"][0]
    assert len(operation["before_preview"]) == 20_000
    assert len(operation["after_preview"]) == 20_000
    assert operation["before_preview"].endswith("…")
    assert operation["after_preview"].endswith("…")
    assert operation["operation_payload"]["content"].endswith("-end")


def test_compiled_previews_show_an_edit_after_character_3000(client):
    session_id = _session()
    before = f"{'x' * 3_000}before{'y' * 994}"
    artifact = _text_artifact(
        session_id,
        path="outputs/long.md",
        content=before,
        title="Long",
    )

    changeset = _compile_tool(
        session_id=session_id,
        tool_name="patch",
        arguments={
            "summary": "Show late edit",
            "rationale": "The candidate must be able to review the changed region.",
            "files": [
                {
                    "path": "outputs/long.md",
                    "base_revision_id": artifact["latest_revision_id"],
                    "hunks": [{"old_text": "before", "new_text": "after!"}],
                }
            ],
        },
    )

    operation = changeset["operations"][0]
    assert operation["before_preview"] != operation["after_preview"]
    assert "before" in operation["before_preview"]
    assert "after!" in operation["after_preview"]


@pytest.mark.parametrize('tool', ['patch', 'edit', 'write'])
def test_deck_compilers_refuse_invalid_changes(client, tool):
    old, new, rule = '</body>', '<script data-id="bad">bad</script></body>', 'forbidden_element'
    from pathlib import Path
    source = (Path(__file__).parents[1] / 'fixtures/deck_v1/sample.html').read_text()
    session_id = _session()
    artifact = workspace_service.create_artifact(
        session_id=session_id, artifact_type='html', title='Deck', content=source,
        created_by_actor='system', metadata={'path': 'deck.html', 'content_mode': 'deck_html_v1'},
    )
    entry = {'path': 'deck.html', 'base_revision_id': artifact['latest_revision_id']}
    if tool == 'write':
        entry['content'] = source.replace(old, new)
    elif tool == 'patch':
        entry['hunks'] = [{'old_text': old, 'new_text': new}]
    else:
        entry.update(old_text=old, new_text=new)
    with pytest.raises(AssistantToolError, match=f'deck_contract_violation:.*{rule}'):
        _compile_tool(session_id=session_id, tool_name=tool, arguments={
            'summary': 'Edit deck', 'rationale': 'Requested edit',
            'changes' if tool == 'edit' else 'files': [entry],
        })
    assert workspace_service.get_artifact(artifact['artifact_id'])['latest_revision_id'] == artifact['latest_revision_id']


@pytest.mark.parametrize('tool', ['patch', 'edit', 'write'])
def test_deck_compilers_refuse_quote_only_change(client, tool):
    from pathlib import Path
    session_id = _session()
    artifact = workspace_service.create_artifact(
        session_id=session_id, artifact_type='html', title='Deck',
        content=(Path(__file__).parents[1] / 'fixtures/deck_v1/sample.html').read_text(),
        created_by_actor='system', metadata={'path': 'deck.html', 'content_mode': 'deck_html_v1'},
    )
    entry = {'path': 'deck.html', 'base_revision_id': artifact['latest_revision_id']}
    old, new = 'data-id="s1"', "data-id='s1'"
    if tool == 'write':
        entry['content'] = artifact['latest_revision']['content'].replace(old, new)
    elif tool == 'patch':
        entry['hunks'] = [{'old_text': old, 'new_text': new}]
    else:
        entry.update(old_text=old, new_text=new)
    with pytest.raises(AssistantToolError, match=f'{tool}_file_no_op'):
        _compile_tool(session_id=session_id, tool_name=tool, arguments={
            'summary': 'Edit deck', 'rationale': 'Requested edit',
            'changes' if tool == 'edit' else 'files': [entry],
        })


def test_deck_write_canonicalizes_payload_and_projects_previews(client):
    from pathlib import Path
    from app.core.deck_html import canonicalize_deck
    source = (Path(__file__).parents[1] / 'fixtures/deck_v1/sample.html').read_text()
    session_id = _session()
    artifact = workspace_service.create_artifact(
        session_id=session_id, artifact_type='html', title='Deck', content=source,
        created_by_actor='system', metadata={'path': 'deck.html', 'content_mode': 'deck_html_v1'},
    )
    edited = source.replace('Q3 workforce plan', 'Q4 workforce plan').replace('data-id="s1"', "data-id='s1'")
    result = _compile_tool(session_id=session_id, tool_name='write', arguments={
        'summary': 'Edit deck', 'rationale': 'Requested edit',
        'files': [{'path': 'deck.html', 'content': edited}],
    })
    assert workspace_service.get_artifact(artifact['artifact_id'])['latest_revision']['content'] == source
    operation = result['operations'][0]
    assert operation['operation_payload']['content'] == canonicalize_deck(edited).decode()
    for key in ('before_preview', 'after_preview'):
        assert '## Slide 1:' in operation[key]
        assert '<' not in operation[key]


@pytest.mark.parametrize('operation_type', ['create_artifact', 'update_artifact'])
@pytest.mark.parametrize('invalid', [False, True])
def test_deck_persistence_validates_and_canonicalizes_without_compiler(client, operation_type, invalid):
    from pathlib import Path
    from app.core.deck_html import canonicalize_deck
    source = (Path(__file__).parents[1] / 'fixtures/deck_v1/sample.html').read_text()
    session_id = _session()
    existing = workspace_service.create_artifact(
        session_id=session_id, artifact_type='html', title='Deck', content=source,
        created_by_actor='system', metadata={'path': 'deck.html', 'content_mode': 'deck_html_v1'},
    )
    content = source.replace('data-id="s1"', "data-id='s1'").replace('Q3 workforce plan', 'Updated plan')
    if invalid:
        content = content.replace('</body>', '<script>bad</script></body>')
    create = operation_type == 'create_artifact'
    metadata = {'path': 'new.html', 'content_mode': 'deck_html_v1'} if create else {}
    operation = {
        'operation_type': operation_type,
        'target_artifact_id': None if create else existing['artifact_id'],
        'target_artifact_type': 'html',
        'base_revision_id': None if create else existing['latest_revision_id'],
        'operation_payload': {'artifact_type': 'html', 'title': 'Deck', 'content': content, 'metadata': metadata},
        'summary': 'Edit deck', 'before_preview': '', 'after_preview': '',
    }
    def complete():
        return complete_workspace_changeset(session_id=session_id, summary='Deck edit',
                                           rationale='Contract regression', operations=[operation])
    if invalid:
        with pytest.raises(CandidateWorkspaceToolInvocationError, match='deck_contract_violation:forbidden_element'):
            complete()
        assert len(workspace_service.list_artifacts(session_id)) == 1
        assert workspace_service.get_artifact(existing['artifact_id'])['latest_revision_id'] == existing['latest_revision_id']
    else:
        complete()
        artifacts = workspace_service.list_artifacts(session_id)
        revised = next(a for a in artifacts if a['latest_revision']['content'] != source)
        assert revised['latest_revision']['content'] == canonicalize_deck(content).decode()
        assert revised['latest_revision']['metadata']['content_mode'] == 'deck_html_v1'


def test_internal_deck_create_and_append_preserve_canonical_contract(client):
    from pathlib import Path
    from app.content.deck_html_rules import DeckHTMLValidationError
    from app.core.deck_html import canonicalize_deck
    source = (Path(__file__).parents[1] / 'fixtures/deck_v1/sample.html').read_text()
    authored = source.replace('data-id="s1"', "data-id='s1'")
    session_id = _session()
    artifact = workspace_service.create_artifact(
        session_id=session_id, artifact_type='html', title='Deck', content=authored,
        created_by_actor='system', metadata={'path': 'deck.html', 'content_mode': 'deck_html_v1'},
    )
    assert artifact['latest_revision']['content'] == canonicalize_deck(authored).decode()
    with pytest.raises(DeckHTMLValidationError, match='forbidden_element'):
        workspace_service.append_revision(
            artifact_id=artifact['artifact_id'], base_revision_id=artifact['latest_revision_id'],
            content=source.replace('</body>', '<script>bad</script></body>'),
            metadata={'content_mode': 'full'}, created_by_actor='system',
        )
    changed = authored.replace('Q3 workforce plan', 'Updated plan')
    revised = workspace_service.append_revision(
        artifact_id=artifact['artifact_id'], base_revision_id=artifact['latest_revision_id'],
        content=changed, created_by_actor='system',
    )
    assert revised['latest_revision']['content'] == canonicalize_deck(changed).decode()
    assert revised['latest_revision']['metadata']['content_mode'] == 'deck_html_v1'


@pytest.fixture
def deck_write_session(client, admin_headers):
    from deck_helpers import create_deck_smoke_session

    session_id = create_deck_smoke_session(client, admin_headers)
    # A stored deck-only session predates the sample's new output-HTML email slot.
    session = session_repository.get_session(session_id)
    snapshot = deepcopy(session.instrument_snapshot)
    snapshot["pack"]["materials"] = [material for material in snapshot["pack"]["materials"]
        if material["metadata"].get("content_mode") != "output_html_v1"]
    from sqlalchemy import update
    from app.db.session import SessionLocal
    from app.models.sessions import SessionModel

    with SessionLocal.begin() as db:
        db.execute(update(SessionModel).where(SessionModel.id == session_id).values(instrument_snapshot=snapshot))
    return session_id


def test_write_new_deck_seeds_template_and_following_edits_land(deck_write_session):
    from pathlib import Path
    from app.core.deck_html import canonicalize_deck, extract_deck_text, parse_deck
    session_id = deck_write_session
    created = _compile_tool(session_id=session_id, tool_name='write', arguments={
        'summary': 'Create deck', 'rationale': 'Requested deck',
        'files': [{'path': 'new.html', 'content': ''}],
    })
    complete_workspace_changeset(**created)
    artifact = next(a for a in workspace_service.list_artifacts(session_id) if a['latest_revision']['metadata'].get('path') == 'new.html')
    template = (Path(__file__).parents[1] / 'fixtures/deck_v1/template.html').read_text()
    assert artifact['artifact_type'] == 'html'
    assert artifact['latest_revision']['metadata']['content_mode'] == 'deck_html_v1'
    assert artifact['latest_revision']['content'] == canonicalize_deck(template).decode()
    edited = _compile_tool(session_id=session_id, tool_name='patch', arguments={
        'summary': 'Fill deck', 'rationale': 'Requested text', 'files': [{
            'path': 'new.html', 'base_revision_id': artifact['latest_revision_id'], 'hunks': [
                {'old_text': '<h1 data-id="s1-title"></h1>', 'new_text': '<h1 data-id="s1-title">Plan</h1>'},
                {'old_text': '<li data-id="s2-b1"></li>', 'new_text': '<li data-id="s2-b1">First action</li>'},
            ],
        }],
    })
    complete_workspace_changeset(**edited)
    content = workspace_service.get_artifact(artifact['artifact_id'])['latest_revision']['content']
    slides = extract_deck_text(parse_deck(content))['slides']
    assert slides[0]['title'] == 'Plan'
    assert slides[1]['elements'][1]['text'] == 'First action'


@pytest.mark.parametrize(('file_spec', 'error'), [
    ({'path': 'new.html'}, 'write_file_source_invalid'),
    ({'path': 'new.html', 'content': '', 'artifact_type': 'md'}, 'deck_artifact_type'),
    ({'path': 'new.html', 'content': '', 'staged_output_id': 'staged'}, 'write_file_source_invalid'),
])
def test_write_deck_creation_refusals(deck_write_session, file_spec, error):
    session_id = deck_write_session
    before = workspace_service.list_artifacts(session_id)
    with pytest.raises(AssistantToolError, match=f'^{error}$'):
        _compile_tool(session_id=session_id, tool_name='write', arguments={
            'summary': 'Create deck', 'rationale': 'Requested deck', 'files': [file_spec],
        })
    assert workspace_service.list_artifacts(session_id) == before


def test_write_new_deck_refuses_invalid_body_before_storage(deck_write_session):
    from pathlib import Path
    source = (Path(__file__).parents[1] / 'fixtures/deck_v1/template.html').read_text()
    session_id = deck_write_session
    before = workspace_service.list_artifacts(session_id)
    with pytest.raises(AssistantToolError, match='deck_contract_violation:forbidden_element; element_id=bad'):
        _compile_tool(session_id=session_id, tool_name='write', arguments={
            'summary': 'Create deck', 'rationale': 'Requested deck', 'files': [{
                'path': 'new.html', 'artifact_type': 'html',
                'content': source.replace('</body>', '<script data-id="bad"></script></body>'),
            }],
        })
    assert workspace_service.list_artifacts(session_id) == before


@pytest.mark.parametrize('discarded_comment', [False, True])
def test_new_deck_contract_precedes_generic_character_cap(deck_write_session, discarded_comment):
    from pathlib import Path

    source = (Path(__file__).parents[1] / 'fixtures/deck_v1/template.html').read_text()
    content = ('<!--' + 'x' * 200001 + '-->' + source if discarded_comment
               else source.replace('<h1 data-id="s1-title">', '<h1 data-id="s1-title">' + 'x' * 200001))
    session_id = deck_write_session
    before = workspace_service.list_artifacts(session_id)
    arguments = {'summary': 'Create deck', 'rationale': 'Requested deck', 'files': [{
        'path': 'new.html', 'content': content,
    }]}
    if discarded_comment:
        result = _compile_tool(session_id=session_id, tool_name='write', arguments=arguments)
        assert result['operations'][0]['operation_payload']['content'] == source
    else:
        with pytest.raises(AssistantToolError, match='deck_contract_violation:file_size'):
            _compile_tool(session_id=session_id, tool_name='write', arguments=arguments)
    assert workspace_service.list_artifacts(session_id) == before


def test_write_new_deck_full_content_uses_deliverable_mode(deck_write_session):
    from pathlib import Path

    source = (Path(__file__).parents[1] / 'fixtures/deck_v1/sample.html').read_text()
    compiled = _compile_tool(session_id=deck_write_session, tool_name='write', arguments={
        'summary': 'Create deck', 'rationale': 'Requested deck',
        'files': [{'path': 'new.html', 'content': source.replace('data-id="s1"', "data-id='s1'")}],
    })
    complete_workspace_changeset(**compiled)
    artifact = next(a for a in workspace_service.list_artifacts(deck_write_session) if a['latest_revision']['metadata'].get('path') == 'new.html')
    assert artifact['artifact_type'] == 'html'
    assert artifact['latest_revision']['metadata']['content_mode'] == 'deck_html_v1'
    assert artifact['latest_revision']['content'] == source


@pytest.mark.parametrize('content', [''])
def test_write_html_without_deck_deliverable_keeps_main_behavior(client, content):
    session_id = _session()
    compiled = _compile_tool(session_id=session_id, tool_name='write', arguments={
        'summary': 'Create file', 'rationale': 'Requested file',
        'files': [{'path': 'new.html', 'content': content}],
    })
    complete_workspace_changeset(**compiled)
    artifact = workspace_service.list_artifacts(session_id)[0]
    assert artifact['artifact_type'] == 'text'
    assert artifact['latest_revision']['content'] == content
    assert 'content_mode' not in artifact['latest_revision']['metadata']


@pytest.mark.parametrize('content', [''])
def test_write_deck_session_keeps_existing_html_text_file_mode(deck_write_session, content):
    _text_artifact(deck_write_session, path='existing.html', content='Before', title='Existing')
    compiled = _compile_tool(session_id=deck_write_session, tool_name='write', arguments={
        'summary': 'Update file', 'rationale': 'Requested file',
        'files': [{'path': 'existing.html', 'content': content}],
    })
    complete_workspace_changeset(**compiled)
    artifact = next(a for a in workspace_service.list_artifacts(deck_write_session) if a['latest_revision']['metadata'].get('path') == 'existing.html')
    assert artifact['artifact_type'] == 'text'
    assert artifact['latest_revision']['content'] == content
    assert 'content_mode' not in artifact['latest_revision']['metadata']


def test_write_empty_existing_deck_refuses_instead_of_resetting_template(deck_write_session):
    artifact = next(a for a in workspace_service.list_artifacts(deck_write_session)
                    if a['latest_revision']['metadata'].get('content_mode') == 'deck_html_v1')
    before = artifact['latest_revision']
    with pytest.raises(AssistantToolError, match='deck_contract_violation:html_input'):
        _compile_tool(session_id=deck_write_session, tool_name='write', arguments={
            'summary': 'Update file', 'rationale': 'Requested file',
            'files': [{'path': before['metadata']['path'], 'content': ''}],
        })
    assert workspace_service.get_artifact(artifact['artifact_id'])['latest_revision'] == before


@pytest.mark.parametrize('path', ['outputs/Upper.HTML', 'outputs/page.htm', 'notes.md'])
def test_write_new_non_deck_suffix_in_deck_session_stays_text(deck_write_session, path):
    compiled = _compile_tool(session_id=deck_write_session, tool_name='write', arguments={
        'summary': 'Create file', 'rationale': 'Requested file',
        'files': [{'path': path, 'content': ''}],
    })
    complete_workspace_changeset(**compiled)
    artifact = next(a for a in workspace_service.list_artifacts(deck_write_session)
                    if a['latest_revision']['metadata'].get('path') == path)
    assert artifact['artifact_type'] == 'text'
    assert artifact['latest_revision']['content'] == ''
    assert 'content_mode' not in artifact['latest_revision']['metadata']


def test_hidden_deck_deliverable_does_not_enable_deck_writes_or_prompt(client, admin_headers):
    from test_source_pack_workspace import _create_cowork_session, _family_with_deck
    from app.services.candidate_workspace_turn.prompt import _render_prompt, _visible_workspace_manifest

    family, _ = _family_with_deck(candidate_visible=False)
    response = _create_cowork_session(client, admin_headers, str(family.id))
    assert response.status_code == 201, response.text
    session_id = response.json()['id']
    session = session_repository.get_session(session_id)
    deck_materials = [m for m in session.instrument_snapshot['pack']['materials']
                      if m['metadata'].get('content_mode') == 'deck_html_v1']
    assert len(deck_materials) == 1
    assert deck_materials[0]['metadata']['candidate_visible'] is False
    assert deck_materials[0]['metadata']['deliverable'] == 'action_plan'
    artifacts = workspace_service.list_artifacts(session_id)
    assert all(a['latest_revision']['metadata'].get('content_mode') != 'deck_html_v1' for a in artifacts)
    manifest = _visible_workspace_manifest({'session': {'session_id': session_id}, 'artifacts': artifacts}, frozenset())
    prompt = _render_prompt(governed_prompt='', visible_workspace=manifest, shell_available=False)
    assert '## HTML deck contract' not in prompt

    compiled = _compile_tool(session_id=session_id, tool_name='write', arguments={
        'summary': 'Create file', 'rationale': 'Requested file',
        'files': [{'path': 'new.html', 'content': ''}],
    })
    complete_workspace_changeset(**compiled)
    artifact = next(a for a in workspace_service.list_artifacts(session_id)
                    if a['latest_revision']['metadata'].get('path') == 'new.html')
    assert artifact['artifact_type'] == 'text'
    assert artifact['latest_revision']['content'] == ''
    assert 'content_mode' not in artifact['latest_revision']['metadata']
