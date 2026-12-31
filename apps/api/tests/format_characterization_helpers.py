"""Frozen inputs and byte comparisons shared by format projection tests."""

from copy import deepcopy
import json
import os
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

from app.content.candidate_workspace_identity import workspace_content_hash
from app.services.cowork_brief import select_cowork_submission_snapshot


ROOT = Path(__file__).parent / "fixtures" / "format_characterization"
CASES = tuple(path.stem for path in sorted((ROOT / "inputs").glob("*.json")))
ENVELOPES = ("metadata", "no_metadata", "purged")
SESSION_ID = "10000000-0000-0000-0000-000000000001"
ARTIFACT_ID = "20000000-0000-0000-0000-000000000002"
REVISION_ID = "30000000-0000-0000-0000-000000000003"
STAMP = "2026-10-01T12:00:00+00:00"


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def case_input(name):
    return json.loads((ROOT / "inputs" / f"{name}.json").read_bytes())


def artifact_input(name, envelope="metadata"):
    case = case_input(name)
    revision = {
        "revision_id": REVISION_ID,
        "tenant_id": "tenant_a",
        "session_id": SESSION_ID,
        "artifact_id": ARTIFACT_ID,
        "parent_revision_id": None,
        "revision_number": 1,
        "content": deepcopy(case["content"]) if envelope != "purged" else None,
        "content_hash": workspace_content_hash(case["content"]),
        "created_by_actor": "candidate",
        "creation_reason": "candidate_save",
        "content_purged_at": STAMP if envelope == "purged" else None,
        "created_at": STAMP,
    }
    if envelope != "no_metadata":
        revision["metadata"] = deepcopy(case["metadata"])
    return {
        "artifact_id": ARTIFACT_ID,
        "session_id": SESSION_ID,
        "tenant_id": "tenant_a",
        "artifact_type": case["artifact_type"],
        "title": case["title"],
        "status": "active",
        "latest_revision_id": REVISION_ID,
        "latest_revision": revision,
        "created_at": STAMP,
    }


def selected(artifact):
    # A candidate-created file has an unseeded origin, even when its latest metadata is absent.
    current = deepcopy(artifact)
    origin_id = "30000000-0000-0000-0000-000000000000"
    current["latest_revision"].update(revision_number=2, parent_revision_id=origin_id)
    origin = {**artifact["latest_revision"], "revision_id": origin_id, "revision_number": 1, "metadata": {}}
    material = {"reference": {"material_id": "slot"}, "title": "Output", "content": "Draft",
                "metadata": {"candidate_visible": True, "ai_draft": True,
                             "deliverable": "output", "deliverable_label": "Output"}}
    snapshot = {
        "snapshot_version": "1.1", "task_family": {}, "variant": {"prompt": "", "deliverables": ["output"]},
        "task_prompt": "", "pack": {"id": "50000000-0000-0000-0000-000000000005", "materials": [material]},
        "rubric": {}, "flow_config": {}, "attempt": {}, "simulation_spec": {}, "session_scoring_policy": {},
    }
    events = [{"event_type": "workspace_deliverable_selection_changed", "actor": "candidate", "producer": "candidate_workspace",
               "payload": {"deliverable_key": "output", "actor_type": "candidate", "artifact_id": artifact["artifact_id"],
                           "artifact_revision_id": artifact["latest_revision_id"]}}]
    with patch("app.services.cowork_brief.workspace_service.list_artifacts", return_value=[current]), \
            patch("app.services.workspace_deliverable_artifacts.get_session_for_tenant"), \
            patch("app.services.workspace_deliverable_artifacts.read_workspace_artifact_lineage", return_value=([], {origin_id: origin})):
        return select_cowork_submission_snapshot(snapshot, session_id=SESSION_ID, tenant_id="tenant_a", events=events)[0]


def session_input(**updates):
    from app.schemas.sessions import Session

    return Session(
        id=UUID(SESSION_ID), tenant_id="tenant_a", candidate_id="candidate_1",
        task_family_id=UUID("40000000-0000-0000-0000-000000000004"),
        status="submitted", policy={"workspace_runtime": "candidate_workspace"},
        created_at=STAMP, updated_at=STAMP, **updates,
    )


def observe(call):
    """Freeze refusals as well as successful values; unexpected exceptions fail."""
    from app.content.deck_html_rules import DeckHTMLValidationError
    from app.projections.stream import StreamSliceError
    from app.schemas.documents import CandidateWorkspaceDocumentError
    from app.services.source_pack_workspace import SourcePackWorkspaceSeedError
    from app.repositories.sql_store_domains.workspace_errors import CandidateWorkspaceApplyError
    from app.services.candidate_workspace_change_compilers import CandidateWorkspaceChangeCompilerError
    from app.core.workspace_errors import WorkspaceConflictError

    try:
        return {"value": call()}
    except (DeckHTMLValidationError, StreamSliceError, CandidateWorkspaceDocumentError,
            SourcePackWorkspaceSeedError, CandidateWorkspaceApplyError,
            CandidateWorkspaceChangeCompilerError, WorkspaceConflictError) as exc:
        return {"error": {"type": type(exc).__name__, "message": str(exc),
                          **({"rule": exc.rule, "element_id": exc.element_id}
                             if isinstance(exc, DeckHTMLValidationError) else {})}}


def projection_bytes(name, project):
    return encoded({state: project(artifact_input(name, state)) for state in ENVELOPES})


def assert_golden(projection, name, actual):
    path = ROOT / projection / f"{name}.json"
    if os.environ.get("AIW_REGENERATE_GOLDENS") == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(actual)
    assert actual == path.read_bytes(), str(path)
