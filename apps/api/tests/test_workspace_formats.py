"""The format registry: resolution, the durable revision format and the API format fields."""

import pytest
from sqlalchemy import text

from app.content.formats import FormatUnknownError, STORED_FORMATS, resolve_format
from app.content.formats.registry import _REGISTRY
from app.db.session import SessionLocal
from app.repositories.store import store
from app.services.candidate_workspace import workspace_service
from stored_artifacts import stored_artifact
from helpers import create_frozen_session
from workspace_helpers import complete_workspace_changeset

DECK = (__import__("pathlib").Path(__file__).resolve().parents[1] / "fixtures/deck_v1/sample.html").read_text()
DOCUMENT = {"schema_version": "document_v1", "presentation_type": "document", "presentation": {}, "blocks": []}


@pytest.mark.parametrize(("artifact", "revision", "expected"), [
    # A format marker wins over the body shape and the extension.
    ({"artifact_type": "csv", "title": "a.csv"}, {"content": "x", "metadata": {"content_mode": "deck_html_v1"}}, "deck_html_v1"),
    # Access markers are scoring_input.py's; the resolver ignores them.
    ({"artifact_type": "text", "title": "a.json"}, {"content": "{}", "metadata": {"content_mode": " Summary "}}, "json"),
    # A shell output keeps the binary envelope whatever its extension.
    ({"artifact_type": "csv", "title": "a.csv"}, {"content": {"encoding": "base64", "data": "AA=="}}, "binary"),
    ({"artifact_type": "md", "title": "a.md"}, {"content": DOCUMENT}, "document_v1"),
    # artifact_type, then the path extension.
    ({"artifact_type": "html", "title": "a.md"}, {"content": "<p>x</p>"}, "html_text"),
    ({"artifact_type": "text", "title": "a.md"}, {"content": "x", "metadata": {"path": "out/B.XLSX"}}, "workbook"),
    ({"artifact_type": "pdf", "title": "notes"}, {"content": "x"}, "text"),
    # A purged body keeps its stored format, else its marker, else purged_unknown.
    ({"artifact_type": "pdf", "title": "a.pdf"}, {"content": None, "format": "binary"}, "binary"),
    (None, {"content": None, "metadata": {"content_mode": "document_v1"}}, "document_v1"),
    (None, {"content": None, "metadata": {"content_mode": "workbook"}}, "purged_unknown"),
    # A stored format never overrides a body.
    ({"artifact_type": "txt", "title": "a.txt"}, {"content": "x", "format": "purged_unknown"}, "text"),
])
def test_resolver_order(artifact, revision, expected):
    assert resolve_format(artifact, revision).format_id == expected


@pytest.mark.parametrize("mode", ["workbook", 1, ["deck_html_v1"], " output_html_v1", " deck_html_v1", " source_html_v1"])
def test_unknown_content_mode_is_format_unknown(mode):
    with pytest.raises(FormatUnknownError, match="format_unknown"):
        resolve_format(None, {"content": "x", "metadata": {"content_mode": mode}})


def test_registry_covers_stored_formats():
    assert set(STORED_FORMATS) == set(_REGISTRY)
    assert {spec.format_id for spec in _REGISTRY.values() if spec.format_editable} == {
        "text", "csv", "json", "html_text", "deck_html_v1", "output_html_v1"}


def _stored_format(revision_id):
    with SessionLocal() as db:
        return db.execute(text("SELECT format FROM candidate_workspace_artifact_revisions WHERE revision_id = :id"),
                          {"id": revision_id}).scalar_one()


def test_every_revision_write_stores_its_format_and_a_purge_keeps_it(client, candidate_headers):
    session = create_frozen_session(status="active", policy={"raw_content_opt_in": True,
                                                              "direct_edit_capability_version": "1.0"})
    session_id = str(session.id)
    deck = workspace_service.create_artifact(
        session_id=session_id, artifact_type="html", title="deck.html", content=DECK, created_by_actor="assistant",
        metadata={"path": "outputs/deck.html", "content_mode": "deck_html_v1"})
    data = workspace_service.create_artifact(
        session_id=session_id, artifact_type="text", title="data.csv", content="a,b\n", created_by_actor="candidate",
        metadata={"path": "outputs/data.csv"})
    appended = workspace_service.append_revision(
        artifact_id=data["artifact_id"], base_revision_id=data["latest_revision_id"], content="a,b\n1,2\n",
        created_by_actor="assistant", metadata={"path": "outputs/data.csv"})
    saved = client.post(f"/v1/sessions/{session_id}/workspace/artifacts/{data['artifact_id']}/revisions",
                        headers=candidate_headers, json={
                            "base_revision_id": appended["latest_revision_id"], "content": "a,b\n3,4\n",
                            "base_content_hash": appended["latest_revision"]["content_hash"],
                            "client_save_id": "c80b916d-21ce-4a37-9e53-261e5cae989a"})
    assert saved.status_code == 201, saved.text
    complete_workspace_changeset(session_id=session_id, summary="Update", rationale="Update", operations=[{
        "operation_type": "update_artifact", "target_artifact_id": deck["artifact_id"], "target_artifact_type": "html",
        "base_revision_id": deck["latest_revision_id"], "operation_payload": {"content": DECK, "metadata": {}},
        "before_preview": "", "after_preview": "", "summary": "Update"}])
    applied = store.candidate_workspace_artifacts[deck["artifact_id"]]["latest_revision_id"]
    assert applied != deck["latest_revision_id"]
    expected = {deck["latest_revision_id"]: "deck_html_v1", applied: "deck_html_v1", data["latest_revision_id"]: "csv",
                appended["latest_revision_id"]: "csv", saved.json()["artifact"]["latest_revision_id"]: "csv"}
    assert {revision_id: _stored_format(revision_id) for revision_id in expected} == expected

    with SessionLocal() as db:
        db.execute(text("UPDATE candidate_workspace_artifact_revisions SET content = NULL, content_purged_at = now() "
                        "WHERE session_id = :id"), {"id": session_id})
        db.commit()
    history = client.get(f"/v1/sessions/{session_id}/workspace/artifacts/{data['artifact_id']}/revisions",
                         headers=candidate_headers)
    assert history.status_code == 200, history.text
    assert [row["format"] for row in history.json()["items"]] == ["csv", "csv", "csv"]


PARAGRAPH = {**DOCUMENT, "blocks": [{"block_id": "p1", "block_type": "paragraph", "text": "Hello", "marks": [],
                                     "attributes": {}}]}
# path: (artifact_type, content, status, extra metadata, format, format_editable)
MATRIX = {
    "outputs/memo.md": ("md", "Memo", "active", {}, "text", True),
    "outputs/config.yaml": ("text", "a: 1", "active", {}, "text", False),
    "sources/data.csv": ("csv", "a,b", "source", {}, "csv", True),
    "outputs/book.xlsx": ("xlsx", "Sheet", "active", {}, "workbook", False),
    "outputs/run.pdf": ("pdf", {"encoding": "base64", "data": "AA=="}, "active", {}, "binary", False),
    "outputs/deck.html": ("html", DECK, "active", {"content_mode": "deck_html_v1"}, "deck_html_v1", True),
    "outputs/plan.md": ("document", PARAGRAPH, "active", {}, "document_v1", False),
    "outputs/purged.md": ("md", "Gone", "active", {}, "text", False),
}


def _save(client, headers, session_id, item):
    latest = item["latest_revision"]
    content = latest["content"]
    body = ({"document_transaction": {"schema_version": "document_transaction_v1", "operations": [{
        "op": "replace_text", "block_id": "p1", "start_utf16": 0, "end_utf16": 5, "expected_text": "Hello", "text": "Hi"}]}}
        if isinstance(content, dict) and "schema_version" in content
        else {"content": content.replace("</h1>", " v2</h1>", 1) + "\n" if isinstance(content, str) else "Changed"})
    return client.post(f"/v1/sessions/{session_id}/workspace/artifacts/{item['artifact_id']}/revisions", headers=headers,
                       json={**body, "base_revision_id": latest["revision_id"], "base_content_hash": latest["content_hash"],
                             "client_save_id": str(__import__("uuid").uuid4())})


@pytest.mark.parametrize(("status", "policy"), [("active", {"direct_edit_capability_version": "1.0"}),
                                                ("active", {}), ("submitted", {"direct_edit_capability_version": "1.0"})])
def test_read_only_matches_a_save_attempt(client, candidate_headers, status, policy):
    session_id = str(create_frozen_session(status=status, policy=policy).id)
    for path, (artifact_type, content, artifact_status, metadata, *_expected) in MATRIX.items():
        stored_artifact(session_id=session_id, artifact_type=artifact_type, title=path, content=content,
                                          created_by_actor="system", status=artifact_status, metadata={"path": path, **metadata})
    with SessionLocal() as db:
        db.execute(text("UPDATE candidate_workspace_artifact_revisions SET content = NULL, content_purged_at = now() "
                        "WHERE session_id = :id AND metadata ->> 'path' = 'outputs/purged.md'"), {"id": session_id})
        db.commit()
    response = client.get(f"/v1/sessions/{session_id}/workspace/artifacts", headers=candidate_headers)
    assert response.status_code == 200, response.text
    items = {item["title"]: item for item in response.json()["items"]}
    assert {path: (item["format"], item["format_editable"]) for path, item in items.items()} == {
        path: tuple(row[4:]) for path, row in MATRIX.items()}
    open_session = status == "active" and policy
    for path, item in items.items():
        saved = _save(client, candidate_headers, session_id, item)
        assert item["read_only"] == (saved.status_code != 201), (path, saved.text)
        assert item["read_only"] == (item["latest_revision"]["read_only"])
        assert item["read_only"] != (open_session and MATRIX[path][2] == "active" and MATRIX[path][5]
                                     and path != "outputs/purged.md")


BAD_DOCUMENT = {**DOCUMENT, "blocks": [{"block_id": 1}]}
BAD_BINARY = {"encoding": "base64", "data": "%%% not base64"}


@pytest.mark.parametrize(("body", "metadata", "code"), [
    (BAD_BINARY, {}, "binary_envelope_invalid"),
    ("x", {"content_mode": "workbook"}, "format_unknown"),
])
def test_write_hooks_refuse_bodies_their_format_rejects(body, metadata, code):
    from app.repositories.sql_store_domains.workspace_content import _canonical_workspace_write
    from app.repositories.sql_store_domains.workspace_errors import CandidateWorkspaceApplyError
    from app.services.candidate_workspace_change_compilers import (
        CandidateWorkspaceChangeCompilerError, _canonical_content,
    )

    with pytest.raises(CandidateWorkspaceApplyError, match=f"^{code}$"):
        _canonical_workspace_write(body, metadata)
    with pytest.raises(CandidateWorkspaceChangeCompilerError, match=f"^{code}$"):
        _canonical_content(body, metadata)


def test_unknown_content_mode_is_a_sanitized_conflict(client, candidate_headers):
    from app.core.workspace_errors import WorkspaceConflictError
    from app.services.ai_assistant_tools import AssistantToolError, ai_assistant_host

    session_id = str(create_frozen_session(status="active", policy={"direct_edit_capability_version": "1.0"}).id)
    with pytest.raises(WorkspaceConflictError, match="^format_unknown$"):
        workspace_service.create_artifact(session_id=session_id, artifact_type="txt", title="a.txt", content="x",
                                          created_by_actor="candidate", metadata={"content_mode": "workbook"})
    artifact = workspace_service.create_artifact(session_id=session_id, artifact_type="txt", title="a.txt", content="x",
                                                 created_by_actor="candidate", metadata={"path": "outputs/a.txt"})
    # An older image copies any material content mode into the revision.
    with SessionLocal() as db:
        db.execute(text("UPDATE candidate_workspace_artifact_revisions SET metadata = "
                        "'{\"path\": \"outputs/a.txt\", \"content_mode\": \"Secret mode\"}' WHERE session_id = :id"),
                   {"id": session_id})
        db.commit()
    listed = client.get(f"/v1/sessions/{session_id}/workspace/artifacts", headers=candidate_headers)
    assert listed.status_code == 409 and listed.json()["error_code"] == "format_unknown"
    assert "Secret" not in listed.text
    saved = _save(client, candidate_headers, session_id, {**artifact, "latest_revision": artifact["latest_revision"]})
    assert saved.status_code == 409 and saved.json()["detail"] == "format_unknown"
    with pytest.raises(AssistantToolError, match="^format_unknown$"):
        ai_assistant_host.handle_tool_call(session_id=session_id, tool_name="grep", arguments={"query": "x"},
                                           attached_source_ids=frozenset())


@pytest.mark.parametrize("size", [1, 70_000])
def test_assistant_read_refuses_an_unknown_content_mode_below_and_above_the_truncation_limit(size):
    from app.services.ai_assistant_tools import AssistantToolError, ai_assistant_host
    session_id = str(create_frozen_session(status="active", policy={"direct_edit_capability_version": "1.0"}).id)
    artifact = workspace_service.create_artifact(session_id=session_id, artifact_type="txt", title="a.txt",
                                                 content="x" * size, created_by_actor="candidate",
                                                 metadata={"path": "outputs/a.txt"})
    with SessionLocal() as db:
        db.execute(text("UPDATE candidate_workspace_artifact_revisions SET metadata = "
                        "'{\"path\": \"outputs/a.txt\", \"content_mode\": \"unknown_v1\"}' WHERE session_id = :id"),
                   {"id": session_id})
        db.commit()
    with pytest.raises(AssistantToolError, match="^format_unknown$"):
        ai_assistant_host.handle_tool_call(session_id=session_id, tool_name="read",
                                           arguments={"artifact_id": artifact["artifact_id"]},
                                           attached_source_ids=frozenset())
