"""Pin scoring body capture, content assembly, and access manifests."""

from copy import deepcopy
from pathlib import Path
from uuid import UUID

import pytest

from app.events import SCHEMA_VERSION
from app.content.candidate_workspace_identity import workspace_content_hash
from app.projections.scoring_input import (
    candidate_capability_manifest, candidate_source_contents, scoring_events, scoring_input,
)
from app.projections.stream import StreamSlice
from app.schemas.source_packs import SourcePackMaterial
from app.services.cowork_brief import render_cowork_submission
from app.services.instrument_snapshot import _material_snapshot
from format_characterization_helpers import (
    CASES, ROOT, SESSION_ID, STAMP, artifact_input, assert_golden, case_input, encoded,
    observe, projection_bytes, selected, session_input,
)
import json


def instrument(artifact):
    name = Path(artifact["title"]).stem
    # These historical bodies changed after seeding; their frozen source material stayed valid.
    case = case_input({"invalid_deck": "deck", "document_no_schema": "document"}.get(name, name))
    # Frozen materials retain their original content and always include model-defaulted metadata.
    material = SourcePackMaterial(id="material", title=case["title"], content=case["source_content"],
                                  metadata={**case["metadata"], "candidate_visible": True, "ai_draft": True})
    pack_id = UUID("50000000-0000-0000-0000-000000000005")
    return {
        "snapshot_version": "1.1", "task_family": {}, "variant": {}, "task_prompt": "",
        "pack": {"id": str(pack_id), "materials": [_material_snapshot(pack_id, material)]},
        "rubric": {}, "flow_config": {}, "attempt": {},
        "simulation_spec": {"materials": []}, "session_scoring_policy": {},
    }


def manifest(snapshot, version="1.0"):
    return candidate_capability_manifest(snapshot, workspace_runtime="candidate_workspace",
                                         direct_edit_capability_version=version)


def project(artifact):
    revision = deepcopy(artifact["latest_revision"])
    revision.update(revision_number=2, parent_revision_id="prior")
    event = {
        "id": "event-1", "event_type": "artifact_revision_saved", "schema_version": SCHEMA_VERSION,
        "actor": "candidate", "producer": "candidate_workspace", "trust_class": "server_authoritative",
        "producer_event_id": "save-1", "stream_position": 1, "created_at": STAMP, "occurred_at": STAMP,
        "payload": {"artifact_id": artifact["artifact_id"], "revision_id": revision["revision_id"],
                    "created_by_actor": "candidate", "creation_reason": "candidate_save"},
    }
    stream = StreamSlice(SESSION_ID, "tenant_a", [event], [], [revision], [], [])
    snapshot = instrument(artifact)
    response = None
    if revision["content_purged_at"] is None:
        # A subsequently invalid stored deck still has the response frozen before its corruption.
        source = deepcopy(artifact)
        if Path(artifact["title"]).stem == "invalid_deck":
            previous = case_input("deck")["content"]
            source["latest_revision"].update(content=previous, content_hash=workspace_content_hash(previous))
        response = render_cowork_submission([selected(source)])
    session = session_input(final_response=response, instrument_snapshot=snapshot)
    # Also capture the prior-body projection and its different JSON serialization.
    prior = {**revision, "revision_id": "prior", "revision_number": 1,
             "content": "Prior 中 😀 e\u0301 مرحبا" if revision["content_purged_at"] is None else None,
             "parent_revision_id": None, "content_purged_at": revision["content_purged_at"],
             "created_at": "2026-09-30T12:00:00+00:00"}
    stream.artifact_revisions.insert(0, prior)

    def read_only_sources():
        source_snapshot = instrument(artifact)
        material = source_snapshot["pack"]["materials"][0]
        material["metadata"]["ai_draft"] = False
        return candidate_source_contents(source_snapshot, manifest(source_snapshot))

    def format_events(policy):
        fields = {"artifact_path", "revision_body", "prior_revision_body", "revision_body_truncated"}
        return [{key: value for key, value in event["payload"].items() if key in fields}
                for event in scoring_events(stream, policy)]

    def format_input():
        result = scoring_input(stream, session=session, task_prompt="", memory_context=None, rubric={},
                               task_family_version="v1", deliverable_text="", oral_bundle=None)
        return {"score_input": result.score_input, "candidate_response_sections": result.candidate_response_sections,
                "candidate_capability_manifest": result.candidate_capability_manifest}

    return {
        "events_opted_in": format_events({"raw_content_opt_in": True}),
        "events_opted_out": format_events({"raw_content_opt_in": False}),
        "manifest": observe(lambda: manifest(snapshot)),
        "manifest_without_direct_edit": observe(lambda: manifest(snapshot, None)),
        "source_contents": observe(read_only_sources),
        "scoring_input": observe(format_input),
    }


@pytest.mark.parametrize("name", CASES)
def test_scoring_bytes(client, name):
    assert_golden("scoring", name, projection_bytes(name, project))


MODE_CASES = json.loads((ROOT / "capability_cases.json").read_bytes())


@pytest.mark.parametrize("case", MODE_CASES, ids=lambda case: case["name"])
def test_capability_routing_bytes(case):
    snapshot = instrument(artifact_input("txt"))
    material = SourcePackMaterial(id="material", title=case["title"], content="中 data",
                                  metadata={"candidate_visible": True, "ai_draft": True, **case["metadata"]})
    snapshot["pack"]["materials"] = [_material_snapshot(UUID(snapshot["pack"]["id"]), material)]
    assert_golden("capabilities", case["name"], encoded(observe(lambda: manifest(snapshot))))
