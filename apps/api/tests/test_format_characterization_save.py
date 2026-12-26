"""Save integration uses real repositories and the existing PostgreSQL fixture.

Regeneration records actual database results through AIW_REGENERATE_GOLDENS.
"""

from copy import deepcopy

import pytest

from app.content.candidate_workspace_identity import workspace_content_hash
from app.repositories.runtime import session_repository
from app.repositories.sql_store_domains.workspace_errors import CandidateWorkspaceSaveError
from app.repositories.sql_store_domains.workspace_revisions import SQLWorkspaceRevisionsMixin
from app.repositories.store import store
from format_characterization_helpers import (
    CASES, artifact_input, assert_golden, case_input, encoded,
)


def saved_output(before, after, metadata, format_name):
    owner = SQLWorkspaceRevisionsMixin
    added, removed = owner._candidate_save_line_delta(owner._candidate_save_content_text(before),
                                                     owner._candidate_save_content_text(after))
    return {
        "content": after, "content_hash": workspace_content_hash(after), "metadata": metadata,
        "format": format_name, "bytes_hex": owner._candidate_save_content_bytes(after).hex(),
        "added_lines": added, "removed_lines": removed,
        "byte_delta": len(owner._candidate_save_content_bytes(after)) - len(owner._candidate_save_content_bytes(before)),
    }



def seed_stored_artifact(session, name, envelope="metadata"):
    artifact = artifact_input(name, envelope)
    revision = artifact.pop("latest_revision")
    artifact.update(session_id=str(session.id), created_by_actor="system", updated_at=artifact["created_at"])
    revision.update(session_id=str(session.id), created_by_actor="system", creation_reason="import")
    revision.setdefault("metadata", {})
    # Seed stored envelopes directly so malformed historical decks reach Save unchanged.
    store.candidate_workspace_artifacts[artifact["artifact_id"]] = artifact
    store.candidate_workspace_artifact_revisions[revision["revision_id"]] = revision
    return artifact, revision


@pytest.mark.parametrize("name,envelope", [
    *(pytest.param(name, envelope, id=f"{envelope}-{name}")
      for name in CASES if name not in {"document", "email", "document_no_schema"}
      for envelope in ("metadata", "no_metadata")),
    # Purging replaces every body with None. Keep each request shape, not each old body.
    *(pytest.param(name, "purged", id=f"purged-{name}") for name in ("txt", "deck")),
])
@pytest.mark.postgres
def test_save_bytes(client, name, envelope):
    from helpers import create_frozen_session

    session = create_frozen_session(status="active", policy={"raw_content_opt_in": True,
                                    "direct_edit_capability_version": "1.0"})
    artifact, revision = seed_stored_artifact(session, name, envelope)
    request = deepcopy(case_input(name)["save_requests"][envelope])
    request.setdefault("content", None)
    try:
        revision_id = store.save_candidate_workspace_revision(
            tenant_id="tenant_a", session_id=str(session.id), candidate_id="candidate_1",
            artifact_id=artifact["artifact_id"], base_revision_id=revision["revision_id"],
            base_content_hash=revision["content_hash"], client_save_id="50000000-0000-0000-0000-000000000005",
            **request,
        )
    except CandidateWorkspaceSaveError as exc:
        actual = {"error": str(exc)}
    else:
        saved = store.candidate_workspace_artifact_revisions[revision_id]
        event = session_repository.list_events(session.id)[-1]["payload"]
        actual = {"value": {**saved_output(revision["content"], saved["content"], saved["metadata"], event["format"]),
                            **{key: event[key] for key in ("added_lines", "removed_lines", "byte_delta")}}}
        # Assert the stored identity independently of the test serializer.
        actual["value"]["content_hash"] = saved["content_hash"]
    assert_golden("save", f"{name}-{envelope}", encoded(actual))


def test_line_delta_pairs_a_common_line_inside_a_rewritten_block():
    # In 200 lines or more the matcher skips the frequent blank line, so the block holds it on both sides.
    before = "old\n\n"
    after = "\n".join(f"new {number}\n" for number in range(150))
    assert SQLWorkspaceRevisionsMixin._candidate_save_line_delta(before, after) == (298, 1)
