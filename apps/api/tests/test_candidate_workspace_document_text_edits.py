"""Synthetic edit compiler checks; no persistence or database fixtures required."""

import json
from pathlib import Path
from copy import deepcopy

import pytest
from sqlalchemy.engine import Engine

from app.services.candidate_workspace_change_compilers import (
    CandidateWorkspaceChangeCompilerError,
    compile_edit_changeset,
)
from app.services.candidate_workspace import workspace_service






@pytest.fixture(autouse=True)
def no_database(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("compiler test attempted database access")

    monkeypatch.setattr(Engine, "connect", forbidden)


def _compile(monkeypatch, content, changes, *, metadata=None, status="active"):
    path = (metadata or {}).get("path", "outputs/plan.document")
    artifact = {
        "artifact_id": "artifact-1",
        "artifact_type": "report",
        "title": "Plan",
        "status": status,
        "latest_revision_id": "revision-1",
        "latest_revision": {
            "content": deepcopy(content),
            "content_hash": "hash-1",
            "metadata": {"path": path, **(metadata or {})},
        },
    }
    before = deepcopy(artifact)
    monkeypatch.setattr(workspace_service, "list_artifacts", lambda session_id: [artifact])
    try:
        result = compile_edit_changeset("session-1", {
            "summary": "Update plan",
            "rationale": "Apply requested replacement.",
            "changes": [
                {"path": path, "base_revision_id": "revision-1", **change}
                for change in changes
            ],
        })
    finally:
        assert artifact == before
    return result


def _content(compiled):
    assert len(compiled.operations) == 1
    return compiled.operations[0]["operation_payload"]["content"]




















@pytest.mark.parametrize("content", [{"sheets": []}, {"encoding": "base64", "data": "YQ=="}, None])
def test_other_non_string_bodies_keep_artifact_content_not_text(monkeypatch, content):
    with pytest.raises(CandidateWorkspaceChangeCompilerError, match="^artifact_content_not_text$"):
        _compile(monkeypatch, content, [{"old_text": "a", "new_text": "b"}])






@pytest.mark.parametrize("content_mode", ["text", "csv", "json", "html_text", "output_html_v1", "deck_html_v1"])
def test_string_formats_keep_exact_text_edit_behavior(monkeypatch, content_mode):
    from app.content.formats import canonical_write

    if content_mode == "output_html_v1":
        content = (Path(__file__).parents[1] / "app/resources/output_templates/document.html").read_text()
        old_text, new_text = '<h1 data-id="title"></h1>', '<h1 data-id="title">Changed</h1>'
    elif content_mode == "deck_html_v1":
        case = json.loads((Path(__file__).parent / "fixtures/format_characterization/inputs/deck.json").read_text())
        content = case["content"]
        old_text, new_text = "中 evidence", "Changed evidence"
    else:
        content = '{"draft": "Draft", "value": "Draft"}'
        old_text, new_text = "Draft", "Final"
    if content_mode in {"output_html_v1", "deck_html_v1"}:
        metadata = {"content_mode": content_mode}
    else:
        extension = {"text": "txt", "html_text": "html"}.get(content_mode, content_mode)
        metadata = {"path": f"outputs/plan.{extension}"}
    content, resolved_format = canonical_write(content, metadata)
    assert resolved_format == content_mode
    expected = canonical_write(content.replace(old_text, new_text), metadata)[0]
    after = _content(_compile(monkeypatch, content, [{
        "old_text": old_text, "new_text": new_text, "replace_all": True,
    }], metadata=metadata))
    assert after == expected
