"""Only an output just read by the Assistant can be refreshed in the immediate recovery request."""

from copy import deepcopy

import pytest

from app.content.candidate_workspace_identity import canonical_tool_result
from app.providers.contracts import AssistantToolExchange
from app.services import assistant_file_reads as reads
from app.services.assistant_changeset_errors import changeset_compile_error_result
from app.services.candidate_workspace import workspace_service

PATH = "outputs/order.md"


def recover(history, *, generic=True, saved_at=3):
    return reads.stale_read_context(
        {"message_id": "request", "session_id": "session"},
        {"request": 2, "a": 1, "b": saved_at, "c": saved_at},
        history, generic_v3=generic,
    )


def attempt(*, tool="edit", prior=None, change=None):
    seen = dict(path=PATH, revision_id="a", artifact_id="item", status="active", content="20")
    seen.update(prior or {})
    target = dict(path=PATH, base_revision_id="a")
    target.update(change or {})
    args = {"changes" if tool == "edit" else "files": [target]}
    result = changeset_compile_error_result(tool_name=tool, error_code="stale_base_revision")
    return (
        AssistantToolExchange("one", "read", {"path": PATH}, seen),
        AssistantToolExchange("two", tool, args, result),
    )


@pytest.fixture
def file(monkeypatch):
    item = dict(artifact_id="item", title="order.md", latest_revision_id="b", artifact_type="md", status="active",
                latest_revision=dict(content="16", metadata={"path": PATH}))

    def visible(session_id):
        assert session_id == "session"
        return [item]

    def revisions(artifact_id, *, session_id):
        assert session_id == "session"
        assert artifact_id == item["artifact_id"]
        return [
            dict(revision_id="a" if artifact_id == "item" else "elsewhere", content="20", created_by_actor="system"),
            dict(revision_id=item["latest_revision_id"], content=item["latest_revision"]["content"],
                 created_by_actor="candidate"),
        ]

    monkeypatch.setattr(workspace_service, "list_revisions", revisions)
    monkeypatch.setattr(workspace_service, "list_artifacts", visible)
    return item


@pytest.mark.parametrize("tool", ["write", "edit"])
@pytest.mark.parametrize("multiple", [True, False])
def test_inline_refresh_is_current_complete_and_ephemeral(file, tool, multiple):
    history = attempt(tool=tool)
    if multiple:
        prior, last = history
        history = (AssistantToolExchange("one", "read", {"paths": [PATH, "other"]},
                   {"files": [dict(ok=False, path="other"), prior.output]}), last)
    original = deepcopy(history)
    for revision, content in (("b", "16"), ("c", "17")):
        file["latest_revision_id"] = revision
        file["latest_revision"]["content"] = content
        shown = recover(history)
        assert shown[0] == original[0] and shown[-1].tool_call_id == original[-1].tool_call_id
        assert shown[-1].output["ok"] is False and shown[-1].output["error_code"] == "stale_base_revision"
        assert shown[-1].output["current_file"] == dict(revision_id=revision, content=content, path=PATH)
        assert shown[-1].output["user_diff"] == f"--- {PATH}\n+++ {PATH}\n@@\n-20\n+{content}"
        assert history == original
    later = (*history, history[0])
    assert recover(later) == later


@pytest.mark.parametrize("evidence", [
    {"artifact_id": "other"}, {"revision_id": "wrong"}, {"path": "other"}, {"truncated": True},
    {"ok": False}, {"status": "source"}, {"content_offset": 2},
    {"content": None}, {"metadata": {"content_mode": "source_html_v1"}},
])
def test_refresh_requires_the_same_read_output(file, evidence):
    history = attempt(prior=evidence)
    assert recover(history, saved_at=1) == history
    assert "current_file" not in recover(history)[-1].output


@pytest.mark.parametrize("edit", ["hidden", "read_only", "generated_evidence", "source", "renamed", "purged",
                                  "same", "projection", "missing"])
def test_refresh_never_returns_a_different_partial_or_protected_body(file, edit):
    if edit == "hidden":
        file["artifact_id"] = "other"
    elif edit == "renamed":
        file["latest_revision"]["metadata"]["path"] = "outputs/moved.md"
    elif edit == "purged":
        file["latest_revision"]["content"] = None
    elif edit == "same":
        file["latest_revision_id"] = "a"
    elif edit == "projection":
        file["latest_revision"]["metadata"]["content_mode"] = "source_html_v1"
    elif edit == "missing":
        file["latest_revision"] = None
    else:
        file["status"] = edit
    history = attempt()
    assert recover(history) == history


@pytest.mark.parametrize("path, revision", [(PATH, "b"), ("outputs/other.md", "b"), (PATH, "c")])
def test_refresh_can_supply_only_the_requested_revision(file, path, revision):
    history = recover(attempt(tool="write"))
    change = dict(operation_type="update_artifact", target_artifact_id="item", base_revision_id=revision,
                  operation_payload=dict(metadata=dict(path=path)))
    if path == PATH and revision == "b":
        reads.check_write_reads((change,), [], history)
    else:
        with pytest.raises(reads.AssistantChangesetCompileError, match="write_requires_read"):
            reads.check_write_reads((change,), [], history)


def test_refresh_does_not_read_on_other_errors_or_ambiguous_operations(monkeypatch):
    def unexpected(_):
        raise AssertionError("not a single stale change")

    monkeypatch.setattr(workspace_service, "list_artifacts", unexpected)
    history = attempt()
    before, stale = history
    for rows in ((), (before,)):
        assert recover(rows) == rows
    stale.arguments["changes"].append({"path": PATH, "base_revision_id": "different"})
    assert recover(history) == history
    stale.arguments["changes"].pop()
    stale.output["error_code"] = "saved_edit_conflict"
    assert recover(history) == history


@pytest.mark.parametrize("tool", ["edit", "write", "patch"])
def test_diff_alone_is_not_read_coverage(file, tool):
    history = attempt(tool=tool)[-1:]
    shown = recover(history)
    assert shown[-1].output["user_diff"].endswith("\n-20\n+16")
    assert "current_file" not in shown[-1].output
    assert "user_diff" not in history[-1].output
    change = dict(operation_type="update_artifact", target_artifact_id="item", base_revision_id="b",
                  operation_payload=dict(metadata=dict(path=PATH)))
    with pytest.raises(reads.AssistantChangesetCompileError, match="write_requires_read"):
        reads.check_write_reads((change,), [], shown)


@pytest.mark.parametrize("generic", [False, True])
def test_stale_diff_preserves_changes_across_personas(file, generic):
    output = recover(attempt(), generic=generic)[-1].output
    assert output["user_diff"].endswith("\n-20\n+16")
    assert "Preserve the user's changes, including removals, throughout the file." in output["message"]
    assert ("current_file" in output) == generic


@pytest.mark.parametrize("before,manual,written,current,expected", [
    ("Date\nGoal\nRemove\nEnd", "Date\nTuesday\nGoal\nEnd", "Plan\nDate\nTuesday\nNew goal\nEnd",
     "Plan\nDate\nTuesday\nNew goal\nFriday", "+Tuesday\n@@\n-Remove\n-End\n+Friday"),
    ("A\n\nB", "A\n\nB\n\nP", "A\n\nB\n\nQ\n\nP", "A\n\nB\n\nQ\n\nParticipant", "+\n+Participant"),
])
def test_retry_after_insertions_and_deletions(file, monkeypatch, before, manual, written, current, expected):
    actors = ("system", "candidate", "assistant", "candidate")
    revisions = [
        dict(revision_id=key, created_by_actor=actor, content=text)
        for key, actor, text in zip("abcd", actors, (before, manual, written, current), strict=True)
    ]
    file["latest_revision_id"] = "d"
    file["latest_revision"]["content"] = current
    monkeypatch.setattr(workspace_service, "list_revisions", lambda *a, **k: revisions)
    result = recover(attempt())[-1].output
    assert result["user_diff"] == f"--- {PATH}\n+++ {PATH}\n@@\n{expected}"


def test_no_diff_for_an_earlier_save_unknown_base_or_undo(file):
    history = attempt()
    assert recover(history, saved_at=1, generic=False) == history
    assert "user_diff" not in recover(history, saved_at=1)[-1].output
    unknown = attempt(change={"base_revision_id": "unknown"})
    assert recover(unknown) == unknown
    file["latest_revision"]["content"] = "20"
    assert "user_diff" not in recover(history)[-1].output


@pytest.mark.parametrize("case", ["ambiguous", "race", "projection", "purged", "missing_text", "assistant"])
def test_no_user_diff_for_unverified_changes(file, monkeypatch, case):
    if case == "ambiguous":
        monkeypatch.setattr(workspace_service, "list_artifacts", lambda _: [file, file])
    else:
        list_revisions = workspace_service.list_revisions

        def changed(*args, **kwargs):
            base, current = list_revisions(*args, **kwargs)
            if case == "race":
                current["revision_id"] = "newer"
            elif case == "projection":
                base["metadata"] = {"content_mode": "source_html_v1"}
            elif case == "purged":
                base["content_purged_at"] = "2026-01-01"
            elif case == "missing_text":
                base["content"] = None
            else:
                current["created_by_actor"] = "ai_assistant"
            return [base, current]

        monkeypatch.setattr(workspace_service, "list_revisions", changed)
    history = attempt()
    shown = recover(history)
    assert "user_diff" not in shown[-1].output
    if case != "assistant":
        assert shown == history


@pytest.mark.parametrize("size", [8000, 10500, 11000])
def test_large_changes_fit_the_tool_budget_without_a_partial_file(file, size):
    text = "字" * size
    file["latest_revision"]["content"] = text
    output = recover(attempt())[-1].output
    assert len(canonical_tool_result(output).encode()) <= reads.MAX_ASSISTANT_TOOL_RESULT_BYTES
    assert "\n-20\n+字" in output["user_diff"]
    assert "[Content truncated at " in output["user_diff"]
    if size == 8000:
        assert output["current_file"]["content"] == text
    else:
        assert "current_file" not in output


def test_two_stale_outputs_show_only_their_own_edits(file, monkeypatch):
    other_path = "outputs/notes.md"
    other = dict(file, artifact_id="other", latest_revision_id="d",
                 latest_revision=dict(content="Tuesday", metadata={"path": other_path}))
    revisions = workspace_service.list_revisions

    def both(artifact_id, *, session_id):
        if artifact_id == "item":
            return revisions(artifact_id, session_id=session_id)
        assert (artifact_id, session_id) == ("other", "session")
        return [
            dict(revision_id="c", content="Monday", created_by_actor="system"),
            dict(revision_id="d", content="Tuesday", created_by_actor="candidate"),
        ]

    monkeypatch.setattr(workspace_service, "list_artifacts", lambda _: [other, file])
    monkeypatch.setattr(workspace_service, "list_revisions", both)
    history = attempt(tool="write")
    history[-1].arguments["files"].append({"path": other_path, "base_revision_id": "c"})
    output = recover(history)[-1].output
    assert "current_file" not in output
    assert output["user_diff"] == (
        f"--- {PATH}\n+++ {PATH}\n@@\n-20\n+16\n"
        f"--- {other_path}\n+++ {other_path}\n@@\n-Monday\n+Tuesday"
    )
