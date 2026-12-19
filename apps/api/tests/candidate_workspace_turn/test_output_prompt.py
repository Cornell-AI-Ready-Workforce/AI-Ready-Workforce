"""The output and source contract blocks reach the prompt only when the workspace has such a slot or file."""

import pytest
import yaml

from app.services.assistant import POLICY_PATH
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_turn.prompt import _render_prompt, _visible_workspace_manifest
from html_format_helpers import OUTPUT_PROFILES, SOURCE, output_session, stamped_source_metadata
from workspace_turn_helpers import _artifact, _session

CONTRACTS = {key: "\n".join(value.values()) if isinstance(value, dict) else value
             for key, value in yaml.safe_load(POLICY_PATH.read_text()).items() if key.endswith("_contract")}


def _rendered(session_id, persona="legacy"):
    manifest = _visible_workspace_manifest({"session": {"session_id": session_id},
                                            "artifacts": workspace_service.list_artifacts(session_id)}, frozenset())
    prompt = _render_prompt(governed_prompt="Candidate message:\nRevise the plan.", visible_workspace=manifest,
                            shell_available=False, candidate_request="Revise the plan.", assistant_persona=persona,
                            workspace_context="Shared workspace", conversation="")
    return manifest, prompt


@pytest.mark.parametrize("persona", ["legacy", "generic_v3"])
def test_output_slots_show_their_profile_and_bring_the_output_contract_once(client, persona):
    manifest, prompt = _rendered(output_session(), persona)
    assert {slot["slot_id"]: (slot["content_mode"], slot["profile"]) for slot in manifest["deliverable_slots"]} == {
        key: ("output_html_v1", profile) for key, profile in OUTPUT_PROFILES.items()}
    assert {item["path"]: item.get("content_mode") for item in manifest["artifacts"]
            if item["path"].startswith("outputs/")} == {f"outputs/{key}.html": "output_html_v1" for key in OUTPUT_PROFILES}
    assert [key for key, contract in CONTRACTS.items() if contract in prompt] == ["output_contract"]
    assert prompt.count(CONTRACTS["output_contract"]) == 1


def test_a_visible_source_brings_only_the_source_contract():
    session_id = _session()
    workspace_service.create_artifact(
        session_id=session_id, artifact_type="html", title="dashboard.html", content=SOURCE, created_by_actor="system",
        status="source", metadata={**stamped_source_metadata(), "path": "sources/dashboard.html"})
    manifest, prompt = _rendered(session_id)
    assert "deliverable_slots" not in manifest
    assert [item.get("content_mode") for item in manifest["artifacts"]] == ["source_html_v1"]
    assert [key for key, contract in CONTRACTS.items() if contract in prompt] == ["source_contract"]


def test_a_session_without_html_files_gets_no_html_contract():
    session_id = _session()
    _artifact(session_id)
    manifest, prompt = _rendered(session_id)
    assert "content_mode" not in manifest["artifacts"][0] and "deliverable_slots" not in manifest
    assert not [key for key, contract in CONTRACTS.items() if contract in prompt]
