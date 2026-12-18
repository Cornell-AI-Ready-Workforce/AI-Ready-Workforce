"""A grouped read is one bounded result. Each entry still needs its own access and revision checks."""

from unittest.mock import Mock

import pytest

from app.content.candidate_workspace_identity import canonical_tool_result
from app.services import assistant_file_reads
from app.services.ai_assistant_tools import AssistantToolError, ai_assistant_host
from app.services.candidate_workspace_tool_registry import tool_definitions_for_provider
from app.services.candidate_workspace_turn import tools
from html_format_helpers import SOURCE, stamped_source_metadata


def _file(path, content, *, source=False):
    return {
        "artifact_id": f"id-{path}", "artifact_type": "md", "title": path,
        "status": "source" if source else "active", "latest_revision_id": f"rev-{path}",
        "latest_revision": {"content": content, "metadata": {"path": path}},
    }


@pytest.fixture
def workspace(monkeypatch):
    visible = Mock(return_value=[_file("a.md", "Alpha"), _file("b.md", "Beta")])
    recorded = Mock()
    monkeypatch.setattr(ai_assistant_host, "_visible_artifacts", visible)
    monkeypatch.setattr(ai_assistant_host, "_record_context_read", recorded)
    return visible, recorded


def _read(*, attached=frozenset(), **args):
    return ai_assistant_host.handle_tool_call(
        session_id="ours", tool_name="read", arguments=args, attached_source_ids=attached,
    )


def test_only_generic_assistant_receives_the_paths_argument():
    provider = Mock(model="gemini/gemini-4-hydrogen")
    default = tool_definitions_for_provider(provider)
    generic = tool_definitions_for_provider(provider, assistant_persona="generic_v3")
    assert [d.name for d in default] == [d.name for d in generic]
    assert "paths" not in default[0].parameters["properties"]
    paths = generic[0].parameters["properties"]["paths"]
    assert (paths["minItems"], paths["maxItems"], paths["items"]["type"]) == (2, 4, "string")


def test_one_snapshot_in_request_order_and_only_authorized_entries_count(workspace):
    visible, recorded = workspace
    visible.return_value.append(_file("private.md", "Unattached facts", source=True))
    result = _read(paths=["b.md", "private.md", "other-session.md", "a.md"])
    visible.assert_called_once_with("ours")
    recorded.assert_called_once_with("ours", tool="read", result_count=2)
    b, private, other, a = result["files"]
    assert b == _read(path="b.md")
    assert a == _read(path="a.md")
    assert (private["path"], private["error_code"]) == ("private.md", "source_not_attached")
    assert (other["path"], other["error_code"]) == ("other-session.md", "artifact_not_visible")
    for error in [private, other]:
        assert error["ok"] is False and error["message"]
        assert not {"content", "metadata", "revision_id", "artifact_id"} & error.keys()
    assert "Unattached facts" not in canonical_tool_result(result)


def test_grouped_read_never_disambiguates_by_attachment_and_projects_source_html(workspace):
    visible, _ = workspace
    source = _file("dashboard.html", SOURCE, source=True)
    source["artifact_type"] = "html"
    source["latest_revision"]["metadata"] = stamped_source_metadata(path="dashboard.html")
    visible.return_value.extend([source, _file("a.md", "Also Alpha", source=True)])
    attached = frozenset({source["artifact_id"]})
    result = _read(paths=["a.md", "dashboard.html"], attached=attached)
    ambiguous, dashboard = result["files"]
    assert ambiguous["error_code"] == "artifact_not_visible"
    assert dashboard == _read(path="dashboard.html", attached=attached)
    assert "<script" not in dashboard["content"] and "Revenue" in dashboard["content"]


@pytest.mark.parametrize("args", [
    {"paths": "a.md"}, {"paths": ["a.md"]}, {"paths": ["a", "b", "c", "d", "e"]},
    {"paths": ["a.md", " a.md "]}, {"paths": ["a.md", "../b.md"]}, {"paths": ["a.md", 3]},
    {"paths": ["a.md", "b.md"], "artifact_id": "id-a.md"}, {"paths": ["a.md", "b.md"], "path": "a.md"},
    {"paths": ["a.md", "b.md"], "length": 1}, {"paths": ["a.md", "b.md"], "offset": 0},
])
def test_bad_batch_selector_rejects_the_entire_request(workspace, args):
    with pytest.raises(AssistantToolError, match="^read_paths_invalid$"):
        _read(**args)
    workspace[0].assert_not_called()
    workspace[1].assert_not_called()


def test_batch_budget_leaves_a_complete_large_file_alone_when_the_rest_is_small(workspace):
    visible, _ = workspace
    visible.return_value[0] = _file("a.md", "x" * 55_000)
    result = _read(paths=["a.md", "b.md"])
    assert result["files"] == [_read(path="a.md"), _read(path="b.md")]
    assert len(canonical_tool_result(result).encode()) <= 64_000


def test_batch_byte_budget_preserves_single_path_continuation(workspace):
    visible, _ = workspace
    text = '東京🙂"\n' * 9_000
    visible.return_value = [_file(f"{i}.md", text) for i in range(4)]
    result = _read(paths=[f"{i}.md" for i in range(4)])
    assert len(canonical_tool_result(result).encode()) <= 64_000
    for head in result["files"]:
        pos = 0
        data = b""
        row = head
        while row.get("truncated"):
            returned = row["truncation"]["content_bytes_returned"]
            assert returned > 0
            data += row["content"].encode()[:returned]
            pos += returned
            row = _read(path=head["path"], offset=pos)
            assert row["content_offset"] == pos
        assert data + row["content"].encode() == text.encode()


def test_batch_carry_filters_errors_stale_revisions_and_unattached_sources(workspace, monkeypatch):
    visible, _ = workspace
    visible.return_value.append(_file("source.md", "Facts", source=True))
    result = _read(paths=["a.md", "source.md", "missing.md", "b.md"], attached=frozenset({"id-source.md"}))
    receipt = {"assistant_turn_id": "first", "result": result}
    store = Mock()
    store.candidate_workspace_tool_invocations.values_where.return_value = [receipt]
    monkeypatch.setattr(assistant_file_reads, "store", store)
    visible.return_value[1]["latest_revision_id"] = "later-b"
    carried = assistant_file_reads.list_prior_read_results(
        tenant_id="t", session_id="ours", exclude_assistant_turn_id="next",
        visible_artifacts=visible.return_value, exclude_artifact_ids=frozenset({"id-source.md"}),
    )
    assert carried == [_read(path="a.md")]


@pytest.mark.parametrize("persona", ["generic_v3", None])
def test_only_generic_turns_execute_a_grouped_read(persona, workspace, monkeypatch):
    complete = Mock()
    monkeypatch.setattr(tools, "complete_tool_invocation", complete)
    execute = tools._requested_row_executor(
        append_requested_event=Mock(), assistant_persona=persona, attached_source_ids=frozenset(),
        check_cancelled=Mock(), execute_mutation_row=Mock(), prepared=Mock(), session_id="ours",
    )
    execute({"invocation_id": "one", "tool_name": "read", "arguments": {"paths": ["a.md", "b.md"]}})
    complete.assert_called_once()
    assert complete.call_args.args == ("one",)
    result = complete.call_args.kwargs["result"]
    if persona == "generic_v3":
        assert [f["revision_id"] for f in result["files"]] == ["rev-a.md", "rev-b.md"]
    else:
        assert result["error_code"] == "artifact_selector_invalid"
        workspace[0].assert_not_called()


def test_grouped_read_explains_how_to_correct_the_request(workspace, monkeypatch):
    complete = Mock()
    monkeypatch.setattr(tools, "complete_tool_invocation", complete)
    execute = tools._requested_row_executor(
        append_requested_event=Mock(), assistant_persona="generic_v3", attached_source_ids=frozenset(),
        check_cancelled=Mock(), execute_mutation_row=Mock(), prepared=Mock(), session_id="ours",
    )
    execute({"invocation_id": "one", "tool_name": "read", "arguments": {"paths": ["a.md", "a.md"]}})
    result = complete.call_args.kwargs["result"]
    assert result["error_code"] == "read_paths_invalid"
    assert "2 to 4 distinct" in result["message"] and "offset" in result["message"]
    execute({"invocation_id": "two", "tool_name": "read", "arguments": {"paths": ["a.md", "b.md"]}})
    assert [r["content"] for r in complete.call_args.kwargs["result"]["files"]] == ["Alpha", "Beta"]
    workspace[0].assert_called_once()


def test_grouped_read_still_needs_an_explicit_attachment_set(workspace):
    with pytest.raises(AssistantToolError, match="^attached_source_ids_required$"):
        _read(paths=["a.md", "b.md"], attached=None)
    workspace[0].assert_not_called()


def test_large_metadata_does_not_fail_other_reads_or_offer_a_zero_byte_continuation(workspace):
    visible, _ = workspace
    visible.return_value[0]["latest_revision"]["metadata"]["extra"] = "x" * 37_000
    visible.return_value[1] = _file("b.md", "x" * 49_000)
    rejected, successful = _read(paths=["a.md", "b.md"])["files"]
    assert rejected["error_code"] == "read_batch_item_too_large"
    assert "alone" in rejected["message"]
    assert _read(path="a.md")["content"] == "Alpha"
    assert successful == _read(path="b.md")


@pytest.mark.parametrize("previous", ["write", "read", "explicit_length"])
def test_grouped_head_does_not_shorten_an_earlier_complete_read(workspace, monkeypatch, previous):
    visible, _ = workspace
    visible.return_value = [_file("a.md", "x" * 50_000), _file("b.md", "y" * 50_000)]
    receipts = []
    original = _read(path="a.md", **({"length": 50_000} if previous == "explicit_length" else {}))
    if previous == "write":
        visible.return_value[0]["latest_revision"].update(
            created_by_actor="assistant", created_from_changeset_id="change",
        )
    else:
        receipts.append({"result": original, "completed_at": 1})
    later = _read(paths=["a.md", "b.md"])
    assert later["files"][0]["truncated"]
    receipts.append({"result": later, "completed_at": 2})
    store = Mock()
    store.candidate_workspace_tool_invocations.values_where.return_value = receipts
    monkeypatch.setattr(assistant_file_reads, "store", store)

    carried = assistant_file_reads.list_prior_read_results(
        tenant_id="t", session_id="ours", exclude_assistant_turn_id="next",
        visible_artifacts=visible.return_value,
    )

    assert carried == [original, later["files"][1]]


def test_budget_reserves_space_for_the_source_projection_only(workspace):
    visible, _ = workspace
    source = SOURCE.replace("</head>", "<!--" + "x" * 55_000 + "--></head>")
    dashboard = _file("dashboard.html", source, source=True)
    dashboard["artifact_type"] = "html"
    dashboard["latest_revision"]["metadata"] = stamped_source_metadata(source, path="dashboard.html")
    visible.return_value = [_file("a.md", "x" * 45_000), dashboard]
    attached = frozenset({dashboard["artifact_id"]})
    expected = [_read(path="a.md"), _read(path="dashboard.html", attached=attached)]
    assert len(canonical_tool_result({"files": expected}).encode()) <= 64_000

    assert _read(paths=["a.md", "dashboard.html"], attached=attached)["files"] == expected


def test_group_does_not_offer_a_stalled_continuation_when_even_one_read_cannot_advance(workspace):
    visible, _ = workspace
    file = _file("a.md", "x" * 1_000)
    file["latest_revision"]["metadata"]["noise"] = "y" * 63_360
    visible.return_value = [file]
    result = _read(paths=["a.md", "missing"])
    assert [item["error_code"] for item in result["files"]] == [
        "assistant_workspace_tool_result_too_large", "artifact_not_visible",
    ]
    assert "metadata" in result["files"][0]["message"]
