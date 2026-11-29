"""The A/B runner's frozen `read` returns a long file in parts, as the live Assistant read does."""

import pytest

from app.content.candidate_workspace_identity import canonical_tool_result
from app.services.agent_bundle_ab_runner import FrozenWorkspace
from app.services.ai_assistant_tools import AssistantToolError

TEXT = "\n".join(f"Line {index}: Montréal 東京 🙂 " + "x" * 60 for index in range(900))


def _workspace(content: str) -> FrozenWorkspace:
    revision = {"artifact_id": "artifact-1", "revision_id": "rev-1", "content": content, "content_hash": "h" * 64,
                "metadata": {"path": "outputs/long.md"}}
    return FrozenWorkspace.from_packet({"workspace": {"revisions": [revision]}})


def _read(workspace: FrozenWorkspace, **window) -> dict:
    return workspace.execute("read", {"path": "outputs/long.md", **window})


def test_frozen_read_continues_from_each_notice_until_the_whole_file() -> None:
    workspace = _workspace(TEXT)
    parts, result, offset = [], _read(workspace), 0
    while result.get("truncated"):
        assert len(canonical_tool_result(result).encode("utf-8")) <= 64_000
        notice = result["truncation"]["notice"]
        end = offset + result["truncation"]["content_bytes_returned"]
        parts.append(result["content"].removesuffix(notice))
        result, offset = _read(workspace, offset=end), end
        assert result["content_offset"] == end
    parts.append(result["content"])
    assert len(parts) == 2
    assert "".join(parts) == TEXT


def test_frozen_read_returns_the_requested_window() -> None:
    result = _read(_workspace("abcdef"), offset=3, length=2)
    assert result["content"] == "de\n[Content truncated at 5 bytes of 6 total.]"
    assert result["content_offset"] == 3


@pytest.mark.parametrize("window", [{"offset": 7}, {"offset": -1}, {"offset": True}, {"length": 0}, {"offset": "2"}])
def test_frozen_read_refuses_an_invalid_range(window) -> None:
    with pytest.raises(AssistantToolError, match="read_range_invalid"):
        _read(_workspace("abcdef"), **window)


@pytest.mark.parametrize("content_mode", [None, "full", "legacy_unknown"])
@pytest.mark.parametrize("offset", [0, 100])
def test_frozen_non_source_read_ignores_revision_metadata(content_mode, offset) -> None:
    metadata = {"path": "outputs/long.md", "source": "task_pack", "title": "x" * 300}
    revision = {"artifact_id": "artifact-1", "revision_id": "rev-1", "content": TEXT, "content_hash": "h" * 64,
                "metadata": {**metadata, **({"content_mode": content_mode} if content_mode else {})}, "format": "text"}
    workspace = FrozenWorkspace.from_packet({"workspace": {"revisions": [revision]}})

    window = {"offset": offset} if offset else {}
    result = _read(workspace, **window)
    assert result == _read(_workspace(TEXT), **window)
    assert "metadata" not in result and "format" not in result
