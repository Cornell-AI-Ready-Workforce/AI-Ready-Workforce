"""Pack validation, pack API writes and seeding for output_html_v1 and source_html_v1 materials."""

from __future__ import annotations

import pytest

from app.repositories.runtime import case_repository, source_pack_repository
from app.services.candidate_workspace import workspace_service
from helpers import create_candidate_workspace_family
from html_format_helpers import DOCUMENT, SOURCE, stamped_source_metadata


def _family(material_id: str, content: str, metadata: dict):
    family = create_candidate_workspace_family()
    pack = source_pack_repository.get_pack(case_repository.case_for_task_family(family.id).source_pack_id)
    materials = [material.model_copy(update={"content": content, "metadata": {**material.metadata, **metadata}})
                 if material.id == material_id else material for material in pack.materials]
    source_pack_repository.save_pack(pack.model_copy(update={"materials": materials}))
    return family, pack.id


def _session(client, admin_headers, family):
    return client.post("/v1/sessions", headers=admin_headers, json={
        "task_family_id": str(family.id), "candidate_id": "candidate_1",
        "policy": {"raw_content_opt_in": False, "workspace_runtime": "candidate_workspace"}})


OUTPUT = {"content_mode": "output_html_v1", "artifact_type": "html", "path": "outputs/plan.html"}


def test_output_and_source_materials_seed_with_their_formats(client, admin_headers, candidate_headers):
    family, _ = _family("action_plan", DOCUMENT, OUTPUT)
    pack = source_pack_repository.get_pack(case_repository.case_for_task_family(family.id).source_pack_id)
    materials = [material.model_copy(update={"content": SOURCE, "metadata": {
        **material.metadata, **stamped_source_metadata(path="sources/dashboard.html")}})
        if material.id == "source_evidence" else material for material in pack.materials]
    source_pack_repository.save_pack(pack.model_copy(update={"materials": materials}))
    response = _session(client, admin_headers, family)
    assert response.status_code == 201, response.text
    seeded = {item["latest_revision"]["metadata"]["material_id"]: item
              for item in workspace_service.list_artifacts(response.json()["id"])}
    assert (seeded["action_plan"]["latest_revision"]["content"], seeded["action_plan"]["status"]) == (DOCUMENT, "active")
    assert seeded["action_plan"]["latest_revision"]["format"] == "output_html_v1"
    assert (seeded["source_evidence"]["latest_revision"]["content"], seeded["source_evidence"]["status"]) == (
        SOURCE, "source")
    assert seeded["source_evidence"]["latest_revision"]["format"] == "source_html_v1"


@pytest.mark.parametrize(("material_id", "content", "metadata", "rule"), [
    ("action_plan", DOCUMENT.replace('data-id="p1"', "data-id='p1'"), OUTPUT, "output_invalid:{key}:action_plan:not_canonical"),
    ("action_plan", DOCUMENT.replace("</main>", "<script>x</script></main>"), OUTPUT,
     "output_invalid:{key}:action_plan:forbidden_element"),
    ("action_plan", DOCUMENT, {**OUTPUT, "artifact_type": "md"}, "output_invalid:{key}:action_plan:output_artifact_type"),
    ("source_evidence", SOURCE, {"content_mode": "source_html_v1", "artifact_type": "html"},
     "source_invalid:{key}:source_evidence:source_unchecked"),
    ("source_evidence", SOURCE + " ", stamped_source_metadata(), "source_invalid:{key}:source_evidence:source_unchecked"),
    ("source_evidence", SOURCE.replace("</body>", "<iframe></iframe></body>"),
     stamped_source_metadata(SOURCE.replace("</body>", "<iframe></iframe></body>")),
     "source_invalid:{key}:source_evidence:source_forbidden_element"),
    ("source_evidence", SOURCE, stamped_source_metadata(artifact_type="md"),
     "source_invalid:{key}:source_evidence:source_artifact_type"),
    ("action_plan", SOURCE, stamped_source_metadata(), "source_invalid:{key}:action_plan:source_ai_draft"),
])
def test_pack_validation_refuses_invalid_html_materials(client, admin_headers, material_id, content, metadata, rule):
    family, _ = _family(material_id, content, metadata)
    response = _session(client, admin_headers, family)
    assert response.status_code == 409, response.text
    assert f"source_pack_material_{rule.format(key='attempt_1')}" in response.json()["detail"]


def test_source_pack_writes_canonicalize_output_materials_and_keep_sources(client, admin_headers):
    family, pack_id = _family("action_plan", DOCUMENT, OUTPUT)
    case_repository.save_task_family(family.model_copy(update={"status": "draft"}))
    materials = [material.model_dump(mode="json") for material in source_pack_repository.get_pack(pack_id).materials]
    for material in materials:
        if material["id"] == "action_plan":
            material["content"] = DOCUMENT.replace('data-id="p1"', "data-id='p1'")
        if material["id"] == "source_evidence":
            material.update(content=SOURCE, metadata={**material["metadata"], **stamped_source_metadata()})
    response = client.patch(f"/v1/source-packs/{pack_id}", headers=admin_headers, json={"materials": materials})
    assert response.status_code == 200, response.text
    saved = {material.id: material.content for material in source_pack_repository.get_pack(pack_id).materials}
    assert (saved["action_plan"], saved["source_evidence"]) == (DOCUMENT, SOURCE)
    for material in materials:
        if material["id"] == "action_plan":
            material["content"] = DOCUMENT.replace("</main>", "<img></main>")
    refused = client.patch(f"/v1/source-packs/{pack_id}", headers=admin_headers, json={"materials": materials})
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == "output_html_invalid:forbidden_element:action_plan"
    assert refused.json()["error_code"] == "output_html_invalid"
