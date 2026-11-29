"""Stored semantic documents remain readable and refuse every mutation boundary."""

import json
from uuid import uuid4

import pytest

from app.content.formats import canonical_write
from app.content.formats.spec import FormatError
from app.core.workspace_errors import WorkspaceConflictError
from app.repositories.runtime import session_repository
from app.repositories.store import store
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_change_compilers import (
    compile_edit_changeset, compile_patch_changeset, compile_write_changeset,
)
from app.services.candidate_workspace_change_errors import CandidateWorkspaceChangeCompilerError
from helpers import create_frozen_session
from workspace_helpers import complete_workspace_changeset


DOCUMENT = {
    "schema_version": "document_v1", "presentation_type": "document", "presentation": {},
    "blocks": [{"block_id": "p1", "block_type": "paragraph", "text": "Before", "attributes": {}, "marks": []}],
}


def legacy_artifact(session_id, *, marker_only=False):
    # Insert a historical row directly; the current write service must never admit it.
    artifact = workspace_service.create_artifact(
        session_id=session_id, artifact_type="md", title="outputs/plan.md", content="Before",
        created_by_actor="system", metadata={"path": "outputs/plan.md"},
    )
    revision_id = artifact["latest_revision_id"]
    revision = store.candidate_workspace_artifact_revisions[revision_id]
    revision.update(content="Before" if marker_only else DOCUMENT, format="document_v1",
                    metadata={"path": "outputs/plan.md", **({"content_mode": "document_v1"} if marker_only else {})})
    store.candidate_workspace_artifact_revisions[revision_id] = revision
    return workspace_service.get_artifact(artifact["artifact_id"])


@pytest.fixture
def legacy(client):
    session_id = str(create_frozen_session(status="active", policy={
        "raw_content_opt_in": True, "direct_edit_capability_version": "1.0",
        "assistant_mode": "assessment_ai_assisted",
    }).id)
    return session_id, legacy_artifact(session_id)


@pytest.mark.parametrize("marker_only", [False, True])
@pytest.mark.parametrize("restore", [False, True])
def test_candidate_save_and_restore_refuse_retired_format(client, candidate_headers, marker_only, restore):
    session_id = str(create_frozen_session(status="active", policy={"direct_edit_capability_version": "1.0"}).id)
    artifact = legacy_artifact(session_id, marker_only=marker_only)
    revision = artifact["latest_revision"]
    root = f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}"
    body = {"base_revision_id": revision["revision_id"], "base_content_hash": revision["content_hash"],
            "client_save_id": str(uuid4())}
    route = f"/revisions/{revision['revision_id']}/restore" if restore else "/revisions"
    if not restore:
        body["content"] = "After"
    events = session_repository.list_events(session_id)
    response = client.post(root + route, headers=candidate_headers, json=body)
    assert response.status_code == 409, response.text
    assert response.json()["error_code"] == "format_retired"
    assert "convert_material" in response.json()["detail"]
    assert len(workspace_service.list_revisions(artifact["artifact_id"])) == 1
    assert session_repository.list_events(session_id) == events
    read = client.get(root, headers=candidate_headers)
    assert read.status_code == 200, read.text
    assert read.json()["read_only"] is True
    assert read.json()["format_editable"] is False


def test_removed_document_transaction_is_an_unknown_api_field(legacy, client, candidate_headers):
    session_id, artifact = legacy
    revision = artifact["latest_revision"]
    response = client.post(
        f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}/revisions",
        headers=candidate_headers, json={"base_revision_id": revision["revision_id"],
            "base_content_hash": revision["content_hash"], "client_save_id": str(uuid4()), "content": "After",
            "document_transaction": {"schema_version": "document_transaction_v1", "operations": []}},
    )
    assert response.status_code == 422, response.text
    assert response.json()["error_code"] == "validation_error"
    from pydantic import ValidationError
    from app.schemas.workspace import CandidateWorkspaceArtifactRevisionCreate

    with pytest.raises(ValidationError) as error:
        CandidateWorkspaceArtifactRevisionCreate.model_validate({"base_revision_id": revision["revision_id"],
            "base_content_hash": revision["content_hash"], "client_save_id": str(uuid4()), "content": "After",
            "document_transaction": {"operations": []}})
    assert error.value.errors()[0]["type"] == "extra_forbidden"


@pytest.mark.parametrize("restore", [False, True])
@pytest.mark.parametrize("later_revision", [False, True])
def test_historical_save_replays_refuse_retirement(client, candidate_headers, restore, later_revision):
    session_id = str(create_frozen_session(status="active", policy={"direct_edit_capability_version": "1.0"}).id)
    artifact = workspace_service.create_artifact(session_id=session_id, artifact_type="md", title="plan.md",
        content="Before", created_by_actor="system")
    previous_id = artifact["latest_revision_id"]
    if restore:
        artifact = workspace_service.append_revision(artifact_id=artifact["artifact_id"],
            base_revision_id=previous_id, content="After", created_by_actor="system")
    revision = artifact["latest_revision"]
    body = {"base_revision_id": revision["revision_id"], "base_content_hash": revision["content_hash"],
            "client_save_id": str(uuid4())}
    route = f"/revisions/{previous_id}/restore" if restore else "/revisions"
    if not restore:
        body["content"] = "Saved"
    root = f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}"
    first = client.post(root + route, headers=candidate_headers, json=body)
    assert first.status_code == 201, first.text
    saved_id = first.json()["artifact"]["latest_revision_id"]
    saved = store.candidate_workspace_artifact_revisions[saved_id]
    saved.update(content=DOCUMENT, format="document_v1")
    if later_revision:
        historical_id = str(uuid4())
        saved.update(revision_id=historical_id, parent_revision_id=saved_id,
            revision_number=saved["revision_number"] + 1, creation_reason="import", created_by_actor="system",
            created_by_subject=None, client_save_id=None)
        store.candidate_workspace_artifact_revisions[historical_id] = saved
        row = store.candidate_workspace_artifacts[artifact["artifact_id"]]
        row["latest_revision_id"] = historical_id
        store.candidate_workspace_artifacts[artifact["artifact_id"]] = row
    else:
        store.candidate_workspace_artifact_revisions[saved_id] = saved
    count = len(workspace_service.list_revisions(artifact["artifact_id"]))
    replay = client.post(root + route, headers=candidate_headers, json=body)
    assert replay.status_code == 409, replay.text
    assert replay.json()["error_code"] == "format_retired"
    assert len(workspace_service.list_revisions(artifact["artifact_id"])) == count


@pytest.mark.parametrize("kind", ["write", "edit", "patch", "document_edit", "document_patch"])
def test_assistant_compilers_refuse_retired_artifacts(legacy, kind):
    session_id, artifact = legacy
    entry = {"path": "outputs/plan.md", "base_revision_id": artifact["latest_revision_id"]}
    if kind == "write":
        compiler, collection = compile_write_changeset, "files"
        entry["content"] = "After"
    elif kind in {"edit", "document_edit"}:
        compiler, collection = compile_edit_changeset, "changes"
        entry.update(old_text="Before", new_text="After")
    else:
        compiler, collection = compile_patch_changeset, "files"
        entry["hunks"] = [{"old_text": "Before", "new_text": "After"}]
    if kind.startswith("document_"):
        entry = {"path": entry["path"], "base_revision_id": entry["base_revision_id"],
                 "base_content_hash": artifact["latest_revision"]["content_hash"],
                 "operations": [{"op": "delete_block", "block_id": "p1"}]}
    with pytest.raises(CandidateWorkspaceChangeCompilerError, match="^format_retired$"):
        compiler(session_id, {"summary": "Update", "rationale": "Update", collection: [entry]})


def test_append_refuses_metadata_erasure(legacy):
    _, artifact = legacy
    with pytest.raises(WorkspaceConflictError, match="^format_retired$"):
        workspace_service.append_revision(artifact_id=artifact["artifact_id"],
            base_revision_id=artifact["latest_revision_id"], content="After", metadata={}, created_by_actor="assistant")


@pytest.mark.parametrize("boundary", ["compiler", "changeset", "restore"])
def test_read_only_status_precedes_retired_format(legacy, client, candidate_headers, boundary):
    session_id, artifact = legacy
    row = store.candidate_workspace_artifacts[artifact["artifact_id"]]
    row["status"] = "read_only"
    store.candidate_workspace_artifacts[artifact["artifact_id"]] = row
    revision = artifact["latest_revision"]
    if boundary == "compiler":
        with pytest.raises(CandidateWorkspaceChangeCompilerError, match="^artifact_read_only$"):
            compile_edit_changeset(session_id, {"summary": "Update", "rationale": "Update", "changes": [{
                "path": "outputs/plan.md", "base_revision_id": revision["revision_id"],
                "old_text": "Before", "new_text": "After"}]})
    elif boundary == "changeset":
        with pytest.raises(ValueError, match="artifact_read_only"):
            complete_workspace_changeset(session_id=session_id, summary="Update", rationale="Update", operations=[{
                "operation_type": "update_artifact", "target_artifact_id": artifact["artifact_id"],
                "target_artifact_type": "md", "base_revision_id": revision["revision_id"],
                "operation_payload": {"content": "After", "metadata": {}},
                "before_preview": "Before", "after_preview": "After", "summary": "Update"}])
    else:
        response = client.post(
            f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}/revisions/{revision['revision_id']}/restore",
            headers=candidate_headers, json={"base_revision_id": revision["revision_id"],
                "base_content_hash": revision["content_hash"], "client_save_id": str(uuid4())})
        assert response.status_code == 409, response.text
        assert response.json()["detail"] == "artifact_read_only"
    assert len(workspace_service.list_revisions(artifact["artifact_id"])) == 1


@pytest.mark.parametrize("compiler", [compile_write_changeset, compile_patch_changeset])
def test_shell_promotion_cannot_replace_a_retired_destination(legacy, compiler):
    session_id, _ = legacy
    with pytest.raises(CandidateWorkspaceChangeCompilerError, match="^format_retired$"):
        compiler(session_id, {"summary": "Promote", "rationale": "Promote",
            "files": [{"path": "outputs/plan.md", "staged_output_id": str(uuid4())}]})


def test_staged_document_cannot_be_promoted(legacy):
    session_id, _ = legacy
    staged = workspace_service.create_staged_output(session_id=session_id, output_type="document",
        content=DOCUMENT, created_by_actor="assistant",
        metadata={"content_mode": "document_v1", "path": "outputs/new.json"})
    operation = {"operation_type": "promote_staged_output", "target_artifact_id": None,
        "target_artifact_type": "document", "base_revision_id": None, "operation_payload": {
            "staged_output_id": staged["staged_output_id"], "artifact_type": "document", "title": "New",
            "metadata": {"content_mode": "document_v1", "path": "outputs/new.json"}},
        "before_preview": "", "after_preview": "Before", "summary": "Promote"}
    with pytest.raises(ValueError, match="format_retired"):
        complete_workspace_changeset(session_id=session_id, summary="Promote", rationale="Promote", operations=[operation])
    assert len(workspace_service.list_artifacts(session_id)) == 1
    assert workspace_service.get_staged_output(staged["staged_output_id"])["status"] == "staged"


@pytest.mark.parametrize("content,metadata", [(DOCUMENT, {}), ("Before", {"content_mode": "document_v1"})])
def test_new_document_revisions_refused_at_canonical_write(content, metadata):
    with pytest.raises(FormatError, match="^format_retired$"):
        canonical_write(content, metadata)


@pytest.mark.parametrize("operation_type", ["update_artifact", "document_patch"])
@pytest.mark.parametrize("purged", [False, True])
def test_stored_changesets_cannot_bypass_retirement(legacy, operation_type, purged):
    session_id, artifact = legacy
    if purged:
        revision = store.candidate_workspace_artifact_revisions[artifact["latest_revision_id"]]
        revision.update(content=None, content_purged_at="2026-11-17T00:00:00+00:00")
        store.candidate_workspace_artifact_revisions[artifact["latest_revision_id"]] = revision
    operation = {"operation_type": operation_type, "target_artifact_id": artifact["artifact_id"],
        "target_artifact_type": "md", "base_revision_id": artifact["latest_revision_id"],
        "operation_payload": {"content": "After", "metadata": {}, "patch_version": "document_patch_v1",
                              "base_content_hash": artifact["latest_revision"]["content_hash"], "operations": []},
        "before_preview": "Before", "after_preview": "After", "summary": "Update"}
    with pytest.raises(ValueError, match="format_retired"):
        complete_workspace_changeset(session_id=session_id, summary="Update", rationale="Update", operations=[operation])
    assert len(workspace_service.list_revisions(artifact["artifact_id"])) == 1


def test_material_sync_refuses_retired_material_with_path_and_conversion(tmp_path):
    from scripts.curation_sync import material_groups

    folder = tmp_path / "attempt_1"
    folder.mkdir()
    (folder / "plan.json").write_text(json.dumps(DOCUMENT))
    (folder / "plan.json.metadata.yaml").write_text(
        "id: plan\npath: outputs/plan.json\nartifact_type: document\ndeliverable: null\ncontent_mode: document_v1\n")
    with pytest.raises(ValueError, match=r"plan.json.*convert_material"):
        material_groups(tmp_path, material_formats="as_authored")
