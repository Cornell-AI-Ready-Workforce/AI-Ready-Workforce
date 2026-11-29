"""The source contract block reaches the prompt only when the workspace has a visible source."""

import pytest
import yaml

from app.services.assistant import POLICY_PATH
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_turn.prompt import _render_prompt, _visible_workspace_manifest
from html_format_helpers import SOURCE, stamped_source_metadata
from workspace_turn_helpers import _session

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
def test_a_visible_source_brings_only_the_source_contract_once(persona):
    session_id = _session()
    workspace_service.create_artifact(
        session_id=session_id, artifact_type="html", title="dashboard.html", content=SOURCE, created_by_actor="system",
        status="source", metadata={**stamped_source_metadata(), "path": "sources/dashboard.html"})
    manifest, prompt = _rendered(session_id, persona)
    assert [item.get("content_mode") for item in manifest["artifacts"]] == ["source_html_v1"]
    assert [key for key, contract in CONTRACTS.items() if contract in prompt] == ["source_contract"]
    assert prompt.count(CONTRACTS["source_contract"]) == 1
