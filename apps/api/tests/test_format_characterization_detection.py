"""Pin seed routing, semantic normalization, and Save's pure projections."""

from types import SimpleNamespace
from pathlib import Path
import json

import pytest

from app.repositories.sql_store_domains.workspace_content import (
    _candidate_workspace_artifact_format, _canonical_workspace_write,
)
from app.repositories.sql_store_domains.workspace_revisions import SQLWorkspaceRevisionsMixin
from app.content.formats import resolve_format
from app.schemas.source_packs import SourcePackMaterial
from app.services.candidate_workspace import _normalized_workspace_content
from app.services.source_pack_workspace import (
    _artifact_type_for_material, _material_workspace_title, workspace_content_for_material,
)
from format_characterization_helpers import (
    CASES, ENVELOPES, ROOT, artifact_input, assert_golden, case_input, encoded, observe, projection_bytes,
)


def project(artifact):
    revision = artifact["latest_revision"]
    metadata = revision.get("metadata")
    case = case_input(Path(artifact["title"]).stem)
    # SourcePackMaterial's contract is text-only. The input retains each original wire body.
    material = SourcePackMaterial(id="material", title=artifact["title"],
                                  content=case["source_content"], metadata=metadata or {})
    row = SimpleNamespace(metadata_json=metadata)
    format_name = _candidate_workspace_artifact_format(SimpleNamespace(title=artifact["title"]), row)
    content = revision["content"]
    return {
        "seed_title": _material_workspace_title(material),
        "seed_artifact_type": _artifact_type_for_material(material, _material_workspace_title(material)),
        "seed_content": observe(lambda: workspace_content_for_material(material)),
        "normalized": observe(lambda: _normalized_workspace_content(content)),
        "save_format": format_name,
        "save_content_text": SQLWorkspaceRevisionsMixin._candidate_save_content_text(content),
        "save_content_bytes_hex": SQLWorkspaceRevisionsMixin._candidate_save_content_bytes(content).hex(),
    }


@pytest.mark.parametrize("name", CASES)
def test_detection_bytes(name):
    golden = json.loads((ROOT / "detection" / f"{name}.json").read_bytes())
    readers = {state: {key: value for key, value in fields.items() if key != "canonical_write"}
               for state, fields in golden.items()}
    assert projection_bytes(name, project) == encoded(readers)


@pytest.mark.parametrize("name", CASES)
def test_canonical_write_bytes(name):
    golden = json.loads((ROOT / "detection" / f"{name}.json").read_bytes())
    for state in ENVELOPES:
        revision = artifact_input(name, state)["latest_revision"]
        actual = observe(lambda: _canonical_workspace_write(revision["content"], revision.get("metadata")))
        expected = golden[state]["canonical_write"]
        if resolve_format(None, revision).format_id == "document_v1":
            expected = {"error": {"type": "CandidateWorkspaceApplyError", "message": "format_retired"}}
        assert actual == expected


def authored_project(name):
    case = case_input(name)
    material = SourcePackMaterial(id="material", title=case["title"], content=case["authored_content"],
                                  metadata={"presentation_type": name})
    return observe(lambda: workspace_content_for_material(material))






def routing_project():
    output = []
    for row in json.loads((ROOT / "routing_inputs.json").read_bytes()):
        material = SourcePackMaterial(id="material", content="中", **row)
        title = _material_workspace_title(material)
        output.append({"title": title, "seed_type": _artifact_type_for_material(material, title),
                       "save_format": _candidate_workspace_artifact_format(
                           SimpleNamespace(title=row["title"]), SimpleNamespace(metadata_json=row["metadata"]))})
    return output


def test_format_routing_precedence_bytes():
    assert_golden("detection", "routing", encoded(routing_project()))


@pytest.mark.parametrize("name", ["document", "email"])
def test_seed_authored_presentation_bytes(name):
    assert_golden("detection", f"{name}_authored", encoded(authored_project(name)))



@pytest.mark.parametrize("name", ["document", "email"])
def test_seed_presentation_mismatch_bytes(name):
    case = case_input(name)
    material = SourcePackMaterial(id="material", title=case["title"], content=case["source_content"],
                                  metadata={**case["metadata"], "presentation_type": "email" if name == "document" else "document"})
    assert_golden("detection", f"{name}_mismatch", encoded(observe(lambda: workspace_content_for_material(material))))
