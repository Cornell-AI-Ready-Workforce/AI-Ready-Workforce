"""The A/B runner's frozen `read` and `grep` see a source_html_v1 file as production does: its text projection."""

import pytest

from app.content.candidate_workspace_identity import workspace_content_hash
from app.services.agent_bundle_ab_runner import FrozenWorkspace
from app.services.ai_assistant_tools import _artifact_content_text, _artifact_read_result
from app.services.assistant_read_truncation import _truncate_read_result
from html_format_helpers import SOURCE, stamped_source_metadata

PATH = "sources/dashboard.html"
REVISION = {"artifact_id": "artifact-1", "revision_id": "rev-1", "content": SOURCE, "content_hash": "h" * 64,
            "metadata": stamped_source_metadata(path=PATH), "format": "source_html_v1"}
# The production artifact row for the same stored revision.
ARTIFACT = {"artifact_id": "artifact-1", "artifact_type": "html", "title": "dashboard.html", "status": "read_only",
            "latest_revision_id": "rev-1", "latest_revision": REVISION}


def _workspace() -> FrozenWorkspace:
    return FrozenWorkspace.from_packet({"workspace": {"revisions": [dict(REVISION)]}})


@pytest.mark.parametrize("window", [{}, {"offset": 40, "length": 200}])
def test_frozen_source_read_matches_the_production_read(window) -> None:
    production = _truncate_read_result(_artifact_read_result(ARTIFACT), **window)
    frozen = _workspace().execute("read", {"path": PATH, **window})

    assert frozen["content"] == production["content"]
    assert frozen.get("content_offset") == production.get("content_offset")
    assert frozen.get("truncation") == production.get("truncation")
    assert "<script" not in frozen["content"]


@pytest.mark.parametrize("query", ["Revenue", "west", "<div"])
def test_frozen_source_grep_matches_the_production_grep(query) -> None:
    production = [(number, line) for number, line in enumerate(_artifact_content_text(ARTIFACT).splitlines(), start=1)
                  if query.casefold() in line.casefold()]
    frozen = _workspace().execute("grep", {"query": query})["matches"]

    assert [(match["line"], match["text"]) for match in frozen] == production


def test_frozen_long_source_read_parts_end_where_production_parts_end() -> None:
    # The frozen result carries content_hash and production's carries artifact_type, status and title, so the
    # byte budget leaves a little different room for text. Both cut back to the last paragraph break, so parts
    # match when paragraphs are longer than that difference, as here; shorter paragraphs can end one break apart.
    paragraphs = "".join(f"<p>Row {index}: {'West region revenue ' * 10}</p>\n" for index in range(400))
    body = SOURCE.split("<body>")[0] + f"<body>\n{paragraphs}</body>\n</html>\n"
    revision = {**REVISION, "content": body, "content_hash": workspace_content_hash(body),
                "metadata": stamped_source_metadata(body, path=PATH)}
    artifact = {**ARTIFACT, "latest_revision": revision}
    workspace = FrozenWorkspace.from_packet({"workspace": {"revisions": [dict(revision)]}})
    offset, parts = 0, 0
    while True:
        window = {"offset": offset} if offset else {}
        frozen = workspace.execute("read", {"path": PATH, **window})
        assert frozen["content"] == _truncate_read_result(_artifact_read_result(artifact), **window)["content"]
        parts += 1
        if not frozen.get("truncated"):
            break
        offset += frozen["truncation"]["content_bytes_returned"]
    assert parts > 1
