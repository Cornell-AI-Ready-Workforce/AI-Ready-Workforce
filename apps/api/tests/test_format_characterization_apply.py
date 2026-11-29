"""Pin preservation of deck mode when an existing changeset is applied."""

import pytest

from app.repositories.store import store
from app.services.candidate_workspace_tool_invocations import CandidateWorkspaceToolInvocationError
from format_characterization_helpers import assert_golden, encoded
from test_format_characterization_changes import changed_content
from test_format_characterization_save import seed_stored_artifact


@pytest.mark.postgres
@pytest.mark.parametrize("body", ["valid", "invalid"])
@pytest.mark.parametrize("incoming", ["absent", "override"])
def test_changeset_deck_apply_bytes(client, body, incoming):
    from helpers import create_frozen_session
    from workspace_helpers import complete_workspace_changeset

    session = create_frozen_session(status="active", policy={"raw_content_opt_in": True})
    artifact, revision = seed_stored_artifact(session, "deck")
    operation = {"operation_type": "update_artifact", "target_artifact_id": artifact["artifact_id"],
                 "target_artifact_type": "html", "base_revision_id": revision["revision_id"],
                 "operation_payload": {"content": "\n" + changed_content("deck" if body == "valid" else "invalid_deck") + "\n",
                                       "metadata": {} if incoming == "absent" else {"content_mode": "full"}},
                 "before_preview": "", "after_preview": "", "summary": "Update"}
    try:
        complete_workspace_changeset(session_id=str(session.id), summary="Update", rationale="Update", operations=[operation])
    except CandidateWorkspaceToolInvocationError as exc:
        actual = {"error": str(exc)}
    else:
        latest_id = store.candidate_workspace_artifacts[artifact["artifact_id"]]["latest_revision_id"]
        latest = store.candidate_workspace_artifact_revisions[latest_id]
        actual = {"value": {key: latest[key] for key in ("content", "content_hash", "metadata")}}
    if body == "invalid":
        assert "error" in actual
        assert actual["error"].startswith("deck_contract_violation:")
        assert store.candidate_workspace_artifacts[artifact["artifact_id"]]["latest_revision_id"] == revision["revision_id"]
    else:
        assert "value" in actual
        assert actual["value"]["metadata"]["content_mode"] == "deck_html_v1"
    assert_golden("changeset_apply", f"{body}-{incoming}", encoded(actual))
