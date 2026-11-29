"""The Assistant `read` tool returns a long file in parts (H14)."""

import pytest

from app.content.candidate_workspace_identity import canonical_tool_result
from app.content.document_compilation import compile_document_v1
from app.content.document_operations import document_v1_to_markdown
from app.services.ai_assistant_tools import AssistantToolError, ai_assistant_host
from stored_artifacts import stored_artifact
from helpers import create_frozen_session

TEXT = "\n".join(f"Line {index}: Montréal 東京 🙂 " + "x" * 60 for index in range(900))


def _read(session_id, artifact, **window):
    return ai_assistant_host.handle_tool_call(
        session_id=session_id, tool_name="read", arguments={"artifact_id": artifact["artifact_id"], **window},
        attached_source_ids=frozenset())


def _file(content, path="outputs/long.md"):
    session_id = str(create_frozen_session(status="active").id)
    artifact = stored_artifact(session_id=session_id, artifact_type="md", title=path, content=content,
                                                 created_by_actor="candidate", metadata={"path": path})
    return session_id, artifact


@pytest.mark.parametrize("size", [50_000, 70_000])
def test_read_returns_whole_file_or_byte_counted_prefix(client, size):
    content = "x" * size
    session_id, artifact = _file(content)
    result = _read(session_id, artifact)
    assert len(canonical_tool_result(result).encode("utf-8")) <= 64_000
    if size == 50_000:
        assert result["content"] == content
        assert "truncated" not in result
    else:
        assert result["truncated"] is True
        returned = result["truncation"]["content_bytes_returned"]
        assert 50_000 < returned < 64_000
        assert result["content"] == f"{content[:returned]}\n[Content truncated at {returned} bytes of 70000 total.]"


@pytest.mark.parametrize("kind", ["text", "document_v1"])
def test_read_continues_from_each_notice_until_the_whole_file(client, kind):
    content = TEXT if kind == "text" else compile_document_v1(TEXT, presentation_type="document", material_id="m")
    session_id, artifact = _file(content)
    # A document is read as its Markdown, as a truncated read was before.
    expected = TEXT if kind == "text" else document_v1_to_markdown(content)
    parts, result, offset = [], _read(session_id, artifact), 0
    while result.get("truncated"):
        assert len(canonical_tool_result(result).encode("utf-8")) <= 64_000
        notice = result["truncation"]["notice"]
        end = offset + result["truncation"]["content_bytes_returned"]
        assert notice == f"[Content truncated at {end} bytes of {result['truncation']['content_bytes_total']} total.]"
        parts.append(result["content"].removesuffix(notice))
        result, offset = _read(session_id, artifact, offset=end), end
        assert result["content_offset"] == end
    parts.append(result["content"])
    assert len(parts) == 2
    assert "".join(parts) == expected


def test_length_returns_whole_characters_and_names_the_next_offset(client):
    session_id, artifact = _file("ab東京cd")
    result = _read(session_id, artifact, offset=2, length=4)
    # 4 bytes from offset 2 end inside 京; the part keeps only whole characters.
    assert result["content"] == "東\n[Content truncated at 5 bytes of 10 total.]"
    assert result["content_offset"] == 2
    assert _read(session_id, artifact, offset=5) == {**_read(session_id, artifact), "content": "京cd", "content_offset": 5}


@pytest.mark.parametrize("window", [{"offset": 11}, {"offset": 3}, {"offset": -1}, {"offset": True}, {"length": 0},
                                    {"offset": "2"}])
def test_invalid_read_range_is_refused(client, window):
    session_id, artifact = _file("ab東京cd")
    with pytest.raises(AssistantToolError, match="read_range_invalid"):
        _read(session_id, artifact, **window)


@pytest.mark.parametrize(("content", "window", "expected"), [
    ("東京", {"length": 1}, None), ("東京", {"length": 2}, None), ("東京", {"offset": 3, "length": 2}, None),
    ("😀a", {"length": 3}, None), ("東京", {"length": 3}, "東\n[Content truncated at 3 bytes of 6 total.]"),
    ("😀a", {"length": 4}, "😀\n[Content truncated at 4 bytes of 5 total.]"), ("😀a", {"offset": 4, "length": 1}, "a"),
])
def test_a_window_too_short_for_the_next_character_is_refused(client, content, window, expected):
    session_id, artifact = _file(content)
    if expected is None:
        with pytest.raises(AssistantToolError, match="read_range_invalid"):
            _read(session_id, artifact, **window)
    else:
        assert _read(session_id, artifact, **window)["content"] == expected
