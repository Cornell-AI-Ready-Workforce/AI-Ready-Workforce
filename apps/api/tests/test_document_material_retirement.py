"""New authoring and generation cannot introduce semantic documents."""

import json

import pytest

from scenario_bundle_fixtures import bundle_library, import_bundle, material, smoke_bundle
from test_document_retirement import DOCUMENT
from test_sync_family_script import active_rows, authored_activation

__all__ = ["bundle_library", "authored_activation"]


@pytest.mark.parametrize("marker", [False, True])
def test_bundle_import_refuses_document_material(client, operator_headers, bundle_library, marker):
    bundle = smoke_bundle()
    item = material(bundle, "refund_policy")
    item["content"] = json.dumps(DOCUMENT)
    if marker:
        item["metadata"]["content_mode"] = "document_v1"
    response = import_bundle(client, operator_headers, bundle, slug="retired", key="retired-import")
    assert response.status_code == 422, response.text
    assert "inputs/refund_policy.md" in response.json()["detail"]
    assert "convert_material" in response.json()["detail"]


def test_activation_refuses_document_material_without_changing_family(client, admin_headers, authored_activation):
    family, payload, _ = authored_activation
    before = active_rows(family)
    item = payload["source_packs"]["attempt_1"][0]
    item["content"] = json.dumps(DOCUMENT)
    item["metadata"]["content_mode"] = "document_v1"
    response = client.post(f"/v1/task-families/{family.id}/activate", headers=admin_headers, json=payload)
    assert response.status_code == 400, response.text
    assert item["metadata"]["path"] in response.json()["detail"]
    assert "convert_material" in response.json()["detail"]
    assert active_rows(family) == before


@pytest.mark.parametrize("mode", [None, "as_authored", "html_v1"])
def test_generator_converts_documents_independent_of_family_format(client, mode):
    from types import SimpleNamespace
    from app.core.source_html import extract_source_text, render_source_text
    from app.repositories.runtime import source_pack_repository
    from app.schemas.source_packs import SourcePack, SourcePackMaterial
    from app.services.generate_job_materials import _persist_worker_synthesized_source_pack
    from app.services.source_packs import GENERATED_SOURCE_PACK_ORIGIN

    policy = SourcePackMaterial(id="ai_use_policy", title="AI-use policy", content="Use the assistant.",
                                metadata={"candidate_visible": True, "artifact_type": "md"})
    pack = SourcePack(tenant_id="tenant_a", title="Generated", materials=[policy],
                      permissions={"source_pack_origin": GENERATED_SOURCE_PACK_ORIGIN})
    source_pack_repository.save_pack(pack)
    source = SourcePackMaterial(id="plan", title="plan.json", content=json.dumps(DOCUMENT), metadata={
        "candidate_visible": True, "artifact_type": "document", "content_mode": "document_v1"})
    failures = SourcePackMaterial(id="known_failure_cases", title="Known failure cases", content="- Omits evidence.",
                                 metadata={"candidate_visible": False, "failure_cases": ["Omits evidence."]})
    saved = _persist_worker_synthesized_source_pack(pack, SimpleNamespace(synthesized_materials=[source, failures]),
                                                   material_formats=mode)
    converted = next(material for material in saved.materials if material.id == "plan")
    assert converted.metadata["content_mode"] == "source_html_v1"
    assert "Before" in render_source_text(extract_source_text(converted.content))


def test_curation_refuses_document_material(client, admin_headers):
    response = client.post("/v1/source-packs", headers=admin_headers, json={
        "title": "Retired", "materials": [{"id": "plan", "title": "sources/plan.json",
        "content": json.dumps(DOCUMENT), "metadata": {"content_mode": "document_v1"}}],
    })
    assert response.status_code == 422, response.text
    assert "sources/plan.json" in response.json()["detail"]
    assert "convert_material" in response.json()["detail"]
