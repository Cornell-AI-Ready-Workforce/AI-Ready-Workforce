import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
import yaml

from app.services.instrument_snapshot import reviewer_key_text_from_snapshot
from scripts import rescore_export as runner

_EXPORT_FILES = ("sessions", "events", "workspace_messages", "artifact_revisions", "changesets", "llm_calls", "reports")
_DIMENSIONS = {"delegation", "description", "discernment", "diligence", "deliver"}


def _packet(tmp_path, task, *, source=None):
    sid = uuid4()
    directory = tmp_path / str(sid)
    directory.mkdir()
    return runner.Packet(
        "P01", task, directory,
        SimpleNamespace(id=sid, tenant_id="test", policy={
            "source_session_id": str(source.session.id) if source else None,
            "feedback_condition": "ai_feedback",
        }),
        SimpleNamespace(events=[], messages=[], artifact_revisions=[], change_sets=[], llm_call_records=[]),
        None, SimpleNamespace(score_input="Submitted plan.", task_prompt="Write the plan.",
                              candidate_capability_manifest={"version": "1.0", "artifacts": []}), set(),
    )


@pytest.fixture
def pack_export(tmp_path):
    from app.schemas.cases import Rubric, RubricDimension
    packet = _packet(tmp_path, 1)
    packet.directory /= "attempt_1"
    packet.directory.mkdir()
    rubric = Rubric(dimensions=[RubricDimension(
        key="delegation", anchor="Frozen anchor.", weight=2.5,
        score_bands={"1": "Frozen low band.", "5": "Frozen high band."},
    )]).model_dump(mode="json")
    instrument = dict(
        snapshot_version="1.0", task_family={"version": "frozen"}, variant={},
        task_prompt="Write the plan.", rubric={**rubric, "owner_tenant_id": "test", "is_global": False},
        flow_config={}, attempt={"index": 1, "key": "attempt_1", "rubric_behavior": "baseline"},
        simulation_spec={"materials": []}, session_scoring_policy={},
        pack={"materials": [
            {"id": "attempt_1_facilitator_key", "title": "Reviewer", "content": "Frozen reviewer body.",
             "metadata": {"path": "reviewer/facilitator_key.md", "candidate_visible": False,
                          "artifact_type": "md", "deliverable": None, "frozen_only": True}},
            {"id": "source", "title": "Source", "content": "Frozen source body.",
             "metadata": {"path": "sources/guide.md", "candidate_visible": True,
                          "artifact_type": "md", "deliverable": None, "authority": "old"}},
            {"id": "unmatched", "title": "Unmatched", "content": "Unmatched frozen body.",
             "metadata": {"candidate_visible": False}},
        ]},
    )
    session = dict(id=str(packet.session.id), tenant_id="test", candidate_id="P01",
                   task_family_id=str(uuid4()), policy={"workspace_runtime": "candidate_workspace"},
                   instrument_snapshot=instrument, final_response=packet.projected.score_input)
    rows = {"sessions": [session]}
    for name in (*_EXPORT_FILES, "participants"):
        (packet.directory / f"{name}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows.get(name, [])))
    (tmp_path / "blind").mkdir()
    (tmp_path / "blind/index.csv").write_text(f"pid,t1_session,t2_session\nP01,{packet.session.id},\n")

    pack_dir = tmp_path / "pack"
    reviewer = pack_dir / "materials/attempt_1/reviewer/facilitator_key.md"
    reviewer.parent.mkdir(parents=True)
    reviewer.write_text("Current reviewer body must not replace the frozen body.\n")
    metadata = dict(id="attempt_1_facilitator_key", path="reviewer/facilitator_key.md",
                    artifact_type="md", deliverable=None, principal_risk_claims=["Capacity claim"], hooks=[
                        {"id": "capacity", "detection_terms": ["capacity"]},
                        {"id": "budget", "detection_terms": ["budget"]},
                    ])
    reviewer.with_name(reviewer.name + ".metadata.yaml").write_text(yaml.safe_dump(metadata))
    source_metadata = pack_dir / "materials/attempt_1/sources/guide.md.metadata.yaml"
    source_metadata.parent.mkdir()
    source_metadata.write_text(yaml.safe_dump({"id": "source", "authority": "current"}))
    manifest = dict(
        name="Synthetic support assessment", role_focus="support_operations", role_context={"tools": ["copilot"]},
        job_description="Review the queue.", core_task_description="Triage the queue and draft a memo.",
        materials_hints=[], constraints={"synthetic_only": True, "primary_block_id": "policy_judgment"},
        variant_intent={"variant_count": 1}, generation_mode="authored", materials_dir="materials",
        publish_template="publish.yaml", flow_config={"attempts": [
            {"key": "attempt_1", "pack_variant": "baseline", "rubric_behavior": "baseline"}]},
        authored_content={
            "attempts": {"attempt_1": {"variants": [{"prompt": "Review the queue against the policy and submit a memo.",
                "skill": "policy", "difficulty_level": "foundation", "estimated_minutes": 20}]}},
            "rubric": {"dimensions": [dict(
                key=key, anchor=f"Current {key} anchor.", evaluation_points=["Review the evidence."],
                evidence_signals=["materials_viewed"], common_failure_modes=["No review."],
                score_bands={"1": f" Current {key} low band. ", "5": f"Current {key} high band."},
            ) for key in sorted(_DIMENSIONS)], "failure_modes": ["No evidence."]},
        },
    )
    (pack_dir / "manifest.yaml").write_text(yaml.safe_dump(manifest))
    return packet, instrument, pack_dir, manifest, metadata


@pytest.mark.parametrize("by_id", [False, True])
def test_pack_override_updates_packet_inputs_and_preserves_frozen_content(pack_export, by_id):
    packet, frozen, pack_dir, _, metadata = pack_export
    if by_id:
        frozen["pack"]["materials"][0]["metadata"].pop("path")
        path = packet.directory / "sessions.jsonl"
        session = json.loads(path.read_text())
        session["instrument_snapshot"] = frozen
        path.write_text(json.dumps(session) + "\n")
    before = json.dumps(frozen).encode()
    override = runner.PackOverride(pack_dir)
    loaded = runner.load_packet("P01", 1, packet.directory, override)
    instrument = loaded.session.instrument_snapshot
    reviewer, source, unmatched = instrument["pack"]["materials"]
    assert reviewer["metadata"] == {**frozen["pack"]["materials"][0]["metadata"], **metadata}
    assert len(reviewer["metadata"]["hooks"]) == 2
    assert source["metadata"] == {**frozen["pack"]["materials"][1]["metadata"], "id": "source", "authority": "current"}
    assert unmatched == frozen["pack"]["materials"][2]
    assert [item["content"] for item in instrument["pack"]["materials"]] == [
        item["content"] for item in frozen["pack"]["materials"]]
    assert reviewer_key_text_from_snapshot(instrument) == "Frozen reviewer body."
    expected_rubric = json.loads(json.dumps(frozen["rubric"]))
    expected_rubric["dimensions"][0]["score_bands"] = {
        "1": "Current delegation low band.", "5": "Current delegation high band."}
    assert instrument["rubric"] == expected_rubric
    assert loaded.projected.rubric == loaded.rubric.model_dump(mode="json")
    assert json.dumps(frozen).encode() == before


def test_no_pack_override_preserves_packet_bytes(pack_export):
    packet, frozen, _, _, _ = pack_export
    paths = {path: path.read_bytes() for path in packet.directory.iterdir()}
    loaded = runner.load_packet("P01", 1, packet.directory)
    explicit_none = runner.load_packet("P01", 1, packet.directory, None)
    assert json.dumps(loaded.session.instrument_snapshot).encode() == json.dumps(frozen).encode()
    assert loaded.session.instrument_snapshot == explicit_none.session.instrument_snapshot
    assert loaded.projected.score_input == explicit_none.projected.score_input
    assert loaded.projected.rubric == explicit_none.projected.rubric
    assert loaded.rubric.dimensions[0].score_bands == frozen["rubric"]["dimensions"][0]["score_bands"]
    assert {path: path.read_bytes() for path in paths} == paths
