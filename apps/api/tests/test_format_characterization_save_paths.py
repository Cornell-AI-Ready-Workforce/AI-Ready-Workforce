"""Pin deck text Save/Restore and deck operations on ordinary text files."""

from copy import deepcopy

import pytest

from app.content.candidate_workspace_identity import workspace_content_hash
from app.repositories.runtime import session_repository
from app.repositories.sql_store_domains.workspace_errors import CandidateWorkspaceSaveError
from app.repositories.store import store
from format_characterization_helpers import assert_golden, case_input, encoded
from test_format_characterization_changes import changed_content
from test_format_characterization_save import seed_stored_artifact


@pytest.mark.postgres
@pytest.mark.parametrize("case", ["text_valid", "text_invalid", "restore_valid", "restore_invalid", "non_deck_ops"])
def test_save_deck_text_paths_bytes(client, case):
    from helpers import create_frozen_session

    session = create_frozen_session(status="active", policy={"raw_content_opt_in": True,
                                    "direct_edit_capability_version": "1.0"})
    artifact, before = seed_stored_artifact(session, "txt" if case == "non_deck_ops" else "deck")
    content = "\n" + changed_content("invalid_deck" if case.endswith("invalid") else "deck") + "\n"
    request = {"content": content}
    if case.startswith("restore"):
        source = deepcopy(before)
        source.update(content=content, content_hash=workspace_content_hash(content))
        store.candidate_workspace_artifact_revisions[source["revision_id"]] = source
        before = {**before, "revision_id": "30000000-0000-0000-0000-000000000004", "revision_number": 2,
                  "parent_revision_id": source["revision_id"]}
        store.candidate_workspace_artifact_revisions[before["revision_id"]] = before
        artifact["latest_revision_id"] = before["revision_id"]
        store.candidate_workspace_artifacts[artifact["artifact_id"]] = artifact
        request = {"content": None, "restored_from_revision_id": source["revision_id"]}
    elif case == "non_deck_ops":
        request = {"content": None, "deck_ops": case_input("deck")["save_requests"]["metadata"]["deck_ops"]}
    try:
        revision_id = store.save_candidate_workspace_revision(
            tenant_id="tenant_a", session_id=str(session.id), candidate_id="candidate_1", artifact_id=artifact["artifact_id"],
            base_revision_id=before["revision_id"], base_content_hash=before["content_hash"],
            client_save_id="50000000-0000-0000-0000-000000000005", **request,
        )
    except CandidateWorkspaceSaveError as exc:
        actual = {"error": str(exc)}
    else:
        saved = store.candidate_workspace_artifact_revisions[revision_id]
        event = session_repository.list_events(session.id)[-1]
        actual = {"value": {key: saved[key] for key in ("content", "content_hash", "metadata")},
                  "event_type": event["event_type"], "format": event["payload"].get("format")}
    if case.endswith("invalid") or case == "non_deck_ops":
        # This invariant also rejects a bypassed validator while regeneration is enabled.
        assert "error" in actual
        if case == "non_deck_ops":
            assert actual["error"] == "artifact_content_type_unsupported"
        else:
            assert actual["error"].startswith("deck_html_invalid:")
        assert store.candidate_workspace_artifacts[artifact["artifact_id"]]["latest_revision_id"] == before["revision_id"]
    else:
        assert "value" in actual
        assert actual["value"]["content"] != content
    assert_golden("save_paths", case, encoded(actual))
