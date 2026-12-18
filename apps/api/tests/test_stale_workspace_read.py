"""Only an output just read by the Assistant can be refreshed in the immediate recovery request."""

from copy import deepcopy

import pytest

from app.providers.contracts import AssistantToolExchange
from app.services import assistant_file_reads as reads
from app.services.assistant_changeset_errors import changeset_compile_error_result
from app.services.candidate_workspace import workspace_service

PATH = "outputs/order.md"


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
        shown = reads.stale_read_context("session", history)
        assert shown[0] == original[0] and shown[-1].tool_call_id == original[-1].tool_call_id
        assert shown[-1].output["ok"] is False and shown[-1].output["error_code"] == "stale_base_revision"
        assert shown[-1].output["current_file"] == dict(revision_id=revision, content=content, path=PATH)
        assert history == original
    later = (*history, history[0])
    assert reads.stale_read_context("session", later) == later


@pytest.mark.parametrize("evidence", [
    {"artifact_id": "other"}, {"revision_id": "wrong"}, {"path": "other"}, {"truncated": True},
    {"ok": False}, {"status": "source"}, {"content_offset": 2},
    {"content": None}, {"metadata": {"content_mode": "source_html_v1"}},
])
def test_refresh_requires_the_same_read_output(file, evidence):
    history = attempt(prior=evidence)
    assert reads.stale_read_context("session", history) == history


@pytest.mark.parametrize("edit", ["hidden", "read_only", "generated_evidence", "source", "renamed", "purged",
                                  "large", "same", "projection", "missing"])
def test_refresh_never_returns_a_different_partial_or_protected_body(file, edit):
    if edit == "hidden":
        file["artifact_id"] = "other"
    elif edit == "renamed":
        file["latest_revision"]["metadata"]["path"] = "outputs/moved.md"
    elif edit == "purged":
        file["latest_revision"]["content"] = None
    elif edit == "large":
        file["latest_revision"]["content"] = "字" * 11000
    elif edit == "same":
        file["latest_revision_id"] = "a"
    elif edit == "projection":
        file["latest_revision"]["metadata"]["content_mode"] = "source_html_v1"
    elif edit == "missing":
        file["latest_revision"] = None
    else:
        file["status"] = edit
    history = attempt()
    assert reads.stale_read_context("session", history) == history


@pytest.mark.parametrize("path, revision", [(PATH, "b"), ("outputs/other.md", "b"), (PATH, "c")])
def test_refresh_can_supply_only_the_requested_revision(file, path, revision):
    history = reads.stale_read_context("session", attempt(tool="write"))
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
    for rows in ((), (before,), (stale,)):
        assert reads.stale_read_context("session", rows) == rows
    stale.arguments["changes"].append({"path": "outputs/other.md"})
    assert reads.stale_read_context("session", history) == history
    stale.arguments["changes"].pop()
    stale.output["error_code"] = "saved_edit_conflict"
    assert reads.stale_read_context("session", history) == history
