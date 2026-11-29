"""Pin deck metadata propagation and selected context."""

import json
from unittest.mock import patch

import pytest

from app.repositories.store import store
from app.services.candidate_workspace import workspace_service
from format_characterization_helpers import (
    CASES, ROOT, STAMP, artifact_input, assert_golden, encoded, observe, projection_bytes,
)
from test_format_characterization_changes import changed_content


@pytest.mark.parametrize("body", ["valid", "invalid"])
@pytest.mark.parametrize("incoming", ["absent", "override"])
def test_append_deck_revision_bytes(body, incoming):
    artifact = artifact_input("deck")
    revisions = {}
    metadata = None if incoming == "absent" else {"content_mode": "full", "path": "outputs/updated.html"}
    content = changed_content("deck" if body == "valid" else "invalid_deck")
    # Replace map persistence only; append_revision performs the real merge, validation, and hashing.
    with patch.object(workspace_service, "get_artifact", return_value=artifact), \
            patch.object(store, "candidate_workspace_artifacts", {}), \
            patch.object(store, "candidate_workspace_artifact_revisions", revisions), \
            patch("app.services.candidate_workspace._uuid", return_value="30000000-0000-0000-0000-000000000004"), \
            patch("app.services.candidate_workspace._now_iso", return_value=STAMP):
        actual = observe(lambda: workspace_service.append_revision(
            artifact_id=artifact["artifact_id"], base_revision_id=artifact["latest_revision_id"],
            content=content, metadata=metadata, created_by_actor="assistant",
        )["latest_revision"])
    if "value" in actual:
        actual["value"] = {key: actual["value"][key] for key in ("content", "content_hash", "metadata")}
    assert_golden("append_revision", f"{body}-{incoming}", encoded(actual))


CONTEXT_CASES = json.loads((ROOT / "workspace_context_cases.json").read_bytes())


def context_project(artifact):
    from pathlib import Path

    item = {**CONTEXT_CASES[Path(artifact["title"]).stem], "tenant_id": artifact["tenant_id"],
            "session_id": artifact["session_id"], "source_kind": "artifact_revision", "source_id": artifact["artifact_id"],
            "source_revision_id": artifact["latest_revision_id"],
            "source_content_hash": artifact["latest_revision"]["content_hash"]}
    with patch.object(store, "candidate_workspace_artifacts", {artifact["artifact_id"]: artifact}), \
            patch.object(store, "candidate_workspace_artifact_revisions", {artifact["latest_revision_id"]: artifact["latest_revision"]}):
        return observe(lambda: workspace_service._resolve_context_item(item))


@pytest.mark.parametrize("name", CASES)
def test_context_text_bytes(name):
    assert_golden("workspace_context", name, projection_bytes(name, context_project))
