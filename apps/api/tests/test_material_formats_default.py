"""H34: new families store the HTML formats by default; published families and stored sessions keep theirs (H5)."""

from __future__ import annotations

from pathlib import Path
import shutil
from types import SimpleNamespace
from uuid import UUID

import pytest
import yaml

from app.content.candidate_workspace_identity import workspace_content_hash
from app.content.output_slots import output_deliverable_profiles
from app.repositories.runtime import case_repository, session_repository, source_pack_repository
from app.schemas.source_packs import SourcePack, SourcePackMaterial
from app.services.candidate_workspace import workspace_service
from family_unit import attach_unit
from test_authored_manifest_generation import _TestPipelineClient, _load_script

EXAMPLES = Path(__file__).resolve().parents[3] / "examples/assessments/mint-manifests"
OPT_OUT = "  material_formats: as_authored\n"


def no_browser(sources):
    raise AssertionError(f"converted and as-authored materials need no browser load: {sources}")


def _example(tmp_path: Path, name: str, *, opt_out: bool) -> Path:
    copy = tmp_path / name
    shutil.copytree(EXAMPLES / name, copy)
    manifest = copy / "manifest.yaml"
    text = manifest.read_text(encoding="utf-8")
    assert OPT_OUT in text
    if not opt_out:
        manifest.write_text(text.replace(OPT_OUT, ""), encoding="utf-8")
    return manifest


def _import(pipeline, manifest: Path) -> dict:
    return _load_script("import_authored_assessment").import_authored_assessment(
        manifest_path=manifest, client=pipeline, poll_deadline_seconds=30, poll_interval=0.01,
        idempotency_suffix=None, review_note="Synthetic H34 import test.")


def _publish(pipeline, family_id: str, manifest: Path) -> None:
    published = _load_script("publish_family").publish_family(
        family_id=family_id, manifest_path=manifest, template_path=None, client=pipeline)
    assert published["publish_status"] == "published"


def _session(client, admin_headers, family_id: str) -> str:
    response = client.post("/v1/sessions", headers=admin_headers, json={
        "task_family_id": family_id, "candidate_id": "candidate_1",
        "policy": {"workspace_runtime": "candidate_workspace", "raw_content_opt_in": False}})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _materials(family_id: str) -> dict[str, list[tuple]]:
    family = case_repository.get_task_family(UUID(family_id))
    return {attempt.key: [(material.id, material.title, material.content, material.metadata)
                          for material in source_pack_repository.get_pack(attempt.source_pack_id).materials]
            for attempt in family.flow_config.attempts}


def _stored(session_id: str) -> tuple:
    revisions = [(artifact["latest_revision"]["revision_id"], artifact["latest_revision"]["content"],
                  artifact["latest_revision"]["metadata"], artifact["latest_revision"]["format"])
                 for artifact in workspace_service.list_artifacts(session_id)]
    return session_repository.get_session(UUID(session_id)).instrument_snapshot, revisions


def _formats(session_id: str) -> dict[str, tuple[str, str]]:
    return {artifact["latest_revision"]["metadata"]["path"]: (artifact["latest_revision"]["format"], artifact["status"])
            for artifact in workspace_service.list_artifacts(session_id)}


def test_a_new_family_stores_html_formats_and_keeps_them_on_sync(client, admin_headers, monkeypatch, tmp_path):
    monkeypatch.setattr("scripts.check_source_html.run_browser", no_browser)
    manifest = _example(tmp_path, "deck-smoke", opt_out=False)
    pipeline = _TestPipelineClient(client, admin_headers, unit=EXAMPLES / "deck-smoke")
    result = _import(pipeline, manifest)
    assert result["validator_report"]["valid"] is True
    family_id = result["task_family_id"]
    _publish(pipeline, family_id, manifest)
    session_id = _session(client, admin_headers, family_id)
    snapshot = session_repository.get_session(UUID(session_id)).instrument_snapshot
    assert snapshot["flow_config"]["material_formats"] == "html_v1"
    assert output_deliverable_profiles(snapshot) == {"workforce_plan": "deck", "decision_email": "email"}
    assert _formats(session_id) == {
        "inputs/workforce_brief.md": ("source_html_v1", "source"),
        "templates/decision_email.md": ("output_html_v1", "active"),
        "templates/workforce_plan.html": ("output_html_v1", "active"),
    }

    # A later sync from the same Markdown manifest converts again, to the same bytes: no flip back.
    before, stored = _materials(family_id), _stored(session_id)
    synced = _load_script("sync_family").sync_family(family_id=family_id, manifest_path=manifest, client=pipeline)
    assert synced["family"]["version"] == 2 and synced["family"]["flow_config"]["material_formats"] == "html_v1"
    assert _materials(family_id) == before and _stored(session_id) == stored

    # Activation refuses another declared value under its family lock, and changes nothing.
    manifest.write_text(manifest.read_text().replace("flow_config:\n", "flow_config:\n" + OPT_OUT, 1))
    with pytest.raises(RuntimeError, match="material_formats_changed:html_v1:as_authored"):
        _load_script("sync_family").sync_family(family_id=family_id, manifest_path=manifest, client=pipeline)
    assert _materials(family_id) == before and case_repository.get_task_family(UUID(family_id)).version == 2


def test_a_family_from_before_the_cutover_and_its_sessions_stay_byte_unchanged(client, admin_headers, monkeypatch,
                                                                               tmp_path):
    monkeypatch.setattr("scripts.check_source_html.run_browser", no_browser)
    manifest = _example(tmp_path, "generator-smoke", opt_out=True)
    pipeline = _TestPipelineClient(client, admin_headers, unit=EXAMPLES / "generator-smoke")
    family_id = _import(pipeline, manifest)["task_family_id"]
    _publish(pipeline, family_id, manifest)
    # A family published before H34 has no material_formats, and its manifest names none.
    family = case_repository.get_task_family(UUID(family_id))
    flow_config = family.flow_config.model_copy(update={"material_formats": None})
    case_repository.save_task_family(family.model_copy(update={"flow_config": flow_config}))
    session_id = _session(client, admin_headers, family_id)
    before, stored = _materials(family_id), _stored(session_id)
    assert _formats(session_id)["templates/decision_memo.md"] == ("output_html_v1", "active")

    # Re-importing the manifest reaches the same family, and curation refuses to rewrite it.
    with pytest.raises(RuntimeError, match="cannot synchronize materials in status published"):
        _import(pipeline, manifest)
    assert "material_formats" not in client.get(f"/v1/task-families/{family_id}", headers=admin_headers).json()["flow_config"]
    manifest.write_text(manifest.read_text().replace(OPT_OUT, "  material_formats: html_v1\n"))
    with pytest.raises(RuntimeError, match="material_formats_changed:as_authored:html_v1"):
        _load_script("sync_family").sync_family(family_id=family_id, manifest_path=manifest, client=pipeline)
    manifest.write_text(manifest.read_text().replace("  material_formats: html_v1\n", ""))
    synced = _load_script("sync_family").sync_family(family_id=family_id, manifest_path=manifest, client=pipeline)
    assert synced["family"]["version"] == 2 and "material_formats" not in synced["family"]["flow_config"]
    assert _materials(family_id) == before and _stored(session_id) == stored
    assert _formats(_session(client, admin_headers, family_id)) == _formats(session_id)


def test_api_family_creation_defaults_to_html_and_its_generated_sources_validate(client, admin_headers):
    from test_generator_intake_to_draft import _intake_payload, _job_result

    pack = client.post("/v1/business-context/packs", headers=admin_headers, json=_intake_payload()).json()
    accepted = client.post(f"/v1/business-context/packs/{pack['id']}/draft-task-family",
                           headers={**admin_headers, "Idempotency-Key": "h34-api-default"}, json={"variant_count": 5})
    family = _job_result(client, accepted.json()["job_id"], admin_headers)["task_family"]
    assert family["flow_config"]["material_formats"] == "html_v1"
    materials = source_pack_repository.get_pack(UUID(family["flow_config"]["attempts"][0]["source_pack_id"])).materials
    formats = {material.title: material.metadata.get("content_mode") for material in materials
               if material.metadata.get("candidate_visible") is True and material.id != "ai_use_policy"}
    assert formats == {"Employer intake brief": "source_html_v1", "queue_snapshot.csv": None,
                       "refund_policy.md": "source_html_v1", "manager_memo_template.md": "source_html_v1"}
    # The converted sources have no script, so the generator stamps them and the pack validates.
    attach_unit(family["id"])
    report = client.post(f"/v1/task-families/{family['id']}/data-pack/validate", headers=admin_headers).json()
    assert report["valid"] is True, report
    # Regenerating the case through the API also creates a family that records the default.
    regenerated = client.post(f"/v1/cases/{family['case_id']}/generate", json={"mode": "live", "variant_count": 5},
                              headers={**admin_headers, "Idempotency-Key": "h34-api-regenerate"})
    assert _job_result(client, regenerated.json()["job_id"], admin_headers)["task_family"]["flow_config"][
        "material_formats"] == "html_v1"


def test_a_generated_fallback_pack_stores_its_task_brief_as_a_stamped_source(client, admin_headers):
    from app.core.source_html import check_source_stamp
    from app.services.platform_templates import DATA_ANALYST_TEMPLATE_ID
    from test_demo_fixture_mode import _create_fixture_task_family

    family_id, generated = _create_fixture_task_family(client, admin_headers, template_id=DATA_ANALYST_TEMPLATE_ID)
    flow_config = generated["task_family"]["flow_config"]
    assert flow_config["material_formats"] == "html_v1"
    [brief] = [material for material in source_pack_repository.get_pack(
        UUID(flow_config["attempts"][0]["source_pack_id"])).materials if material.id == "task_brief"]
    assert (brief.title, brief.metadata["content_mode"]) == ("task_brief.md", "source_html_v1")
    check_source_stamp(brief.content, brief.metadata)
    attach_unit(family_id)
    report = client.post(f"/v1/task-families/{family_id}/data-pack/validate", headers=admin_headers).json()
    assert report["valid"] is True, report


MENU = """| Service | Unit |
| --- | --- |
| Standard lunch | per person |

Lunch is billed
per person.
"""


def _catalog_materials(tmp_path: Path, quote: str) -> Path:
    attempt = tmp_path / "materials/attempt_1"
    (attempt / "reviewer").mkdir(parents=True)
    (attempt / "menu.md").write_text(MENU)
    (attempt / "menu.md.metadata.yaml").write_text(
        "id: menu\npath: menu.md\ncandidate_visible: true\nartifact_type: md\ndeliverable: null\n")
    (attempt / "reviewer/key.md").write_text("# Key\n")
    service = {"price": "12.50", "source_id": "menu", "source_quote": quote}
    (attempt / "reviewer/key.md.metadata.yaml").write_text(yaml.safe_dump({
        "id": "reviewer_key", "path": "reviewer/facilitator_key.md", "candidate_visible": False, "artifact_type": "md",
        "deliverable": None, "price_catalog": {"version": "1.1.0", "services": {"lunch": service}}}, sort_keys=False))
    return tmp_path / "materials"


def test_conversion_reanchors_catalog_quotes_and_refuses_one_it_cannot_place(tmp_path):
    from scripts.convert_materials import convert_materials_dir

    convert_materials_dir(_catalog_materials(tmp_path / "ok", "Standard lunch"), tmp_path / "ok-out")
    key = yaml.safe_load((tmp_path / "ok-out/attempt_1/reviewer/key.md.metadata.yaml").read_text())
    assert key["price_catalog"]["services"]["lunch"]["source_quote"] == "Standard lunch"
    # A quote across a Markdown line wrap moves onto the converted paragraph text.
    convert_materials_dir(_catalog_materials(tmp_path / "wrap", "billed\nper person"), tmp_path / "wrap-out")
    key = yaml.safe_load((tmp_path / "wrap-out/attempt_1/reviewer/key.md.metadata.yaml").read_text())
    assert key["price_catalog"]["services"]["lunch"]["source_quote"] == "billed per person"
    # Table markup has no counterpart in the converted text.
    with pytest.raises(ValueError, match="^material_conversion_invalid:catalog_quote:lunch:reviewer_key$"):
        convert_materials_dir(_catalog_materials(tmp_path / "bad", "| Standard lunch |"), tmp_path / "bad-out")


def test_publication_refuses_a_catalog_quote_that_its_source_does_not_hold(client, admin_headers):
    from helpers import create_candidate_workspace_family

    family = create_candidate_workspace_family()
    attach_unit(family.id)
    pack = source_pack_repository.get_pack(case_repository.case_for_task_family(family.id).source_pack_id)

    def report(quote: str) -> dict:
        catalog = {"version": "1.1.0", "services": {"lunch": {"source_id": "source_evidence", "source_quote": quote}}}
        materials = [*pack.materials, SourcePackMaterial(id="catalog_key", title="key.md", content="# Key", metadata={
            "candidate_visible": False, "artifact_type": "md", "price_catalog": catalog})]
        source_pack_repository.save_pack(pack.model_copy(update={"materials": materials}))
        return client.post(f"/v1/task-families/{family.id}/data-pack/validate", headers=admin_headers).json()

    assert report("source evidence")["valid"] is True
    refused = report("Standard lunch")
    assert refused["valid"] is False and refused["error"] == "price_catalog_source_quote_invalid:attempt_1:lunch"
    # Catalog validation returns a structured refusal when services is missing or is not an object.
    for services in ([{"source_id": "source_evidence"}], [], "", False, 0, None, "absent"):
        catalog = {"version": "1.1.0"} if services == "absent" else {"version": "1.1.0", "services": services}
        materials = [*pack.materials, SourcePackMaterial(id="catalog_key", title="key.md", content="# Key", metadata={
            "candidate_visible": False, "artifact_type": "md", "price_catalog": catalog})]
        source_pack_repository.save_pack(pack.model_copy(update={"materials": materials}))
        malformed = client.post(f"/v1/task-families/{family.id}/data-pack/validate", headers=admin_headers).json()
        assert (malformed["valid"], malformed["error"]) == (False, "price_catalog_services_invalid:attempt_1"), services
    unhashable = {"version": "1.1.0", "services": {"lunch": {"source_id": ["source_evidence"], "source_quote": "x"}}}
    materials[-1] = materials[-1].model_copy(update={"metadata": {**materials[-1].metadata, "price_catalog": unhashable}})
    source_pack_repository.save_pack(pack.model_copy(update={"materials": materials}))
    refused = client.post(f"/v1/task-families/{family.id}/data-pack/validate", headers=admin_headers).json()
    assert refused["valid"] is False and refused["error"] == "price_catalog_source_quote_invalid:attempt_1:lunch"
    # A published family with that quote still launches, as before: the check guards publication only.
    launched = client.post("/v1/sessions", headers=admin_headers, json={
        "task_family_id": str(family.id), "candidate_id": "candidate_1",
        "policy": {"workspace_runtime": "candidate_workspace", "raw_content_opt_in": False}})
    assert launched.status_code == 201, launched.text


@pytest.mark.parametrize(("material_formats", "policy_mode"), [("html_v1", "source_html_v1"), (None, "source_html_v1")])
def test_the_generator_stores_synthesized_markdown_sources_as_stamped_source_html(material_formats, policy_mode):
    from app.services.generate_job_materials import _persist_worker_synthesized_source_pack
    from app.services.source_packs import GENERATED_SOURCE_PACK_ORIGIN

    policy = SourcePackMaterial(id="ai_use_policy", title="AI-use policy", content="Use only the assistant.",
                                metadata={"candidate_visible": True, "artifact_type": "md"})
    pack = SourcePack(tenant_id="tenant_a", title="Generated", materials=[policy],
                      permissions={"source_pack_origin": GENERATED_SOURCE_PACK_ORIGIN})
    source_pack_repository.save_pack(pack)
    synthesized = [
        SourcePackMaterial(id="refund_policy", title="refund_policy.md", content="# Refunds\n\nAbove 100 needs approval.",
                           metadata={"candidate_visible": True, "artifact_type": "md"}),
        SourcePackMaterial(id="queue", title="queue.csv", content="case,amount\nCS-1,180\n",
                           metadata={"candidate_visible": True, "artifact_type": "csv"}),
        SourcePackMaterial(id="known_failure_cases", title="Known failure cases", content="- Skips approval.",
                           metadata={"candidate_visible": False, "failure_cases": ["Skips approval."]}),
    ]
    updated = _persist_worker_synthesized_source_pack(pack, SimpleNamespace(synthesized_materials=synthesized),
                                                      material_formats=material_formats)
    formats = {material.id: material.metadata.get("content_mode") for material in updated.materials}
    assert formats == {"ai_use_policy": None, "refund_policy": policy_mode, "queue": None, "known_failure_cases": None}
    converted = next(material for material in updated.materials if material.id == "refund_policy")
    assert converted.metadata.get("source_checked_sha256") == (
        workspace_content_hash(converted.content))
    assert converted.title == "refund_policy.md"


def test_a_converted_output_keeps_its_authored_path_and_takes_candidate_saves(client, candidate_headers):
    from helpers import create_frozen_session

    golden = Path(__file__).parent / "fixtures/material_conversion/generator-smoke/attempt_1/templates/decision_memo.md"
    session_id = str(create_frozen_session(status="active", policy={
        "raw_content_opt_in": False, "direct_edit_capability_version": "1.0", "assistant_mode": "assessment_ai_assisted"}).id)
    artifact = workspace_service.create_artifact(
        session_id=session_id, artifact_type="html", title="decision_memo.md", content=golden.read_text(),
        created_by_actor="system", status="active",
        metadata={"content_mode": "output_html_v1", "path": "templates/decision_memo.md"})
    response = client.post(f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}/revisions",
                           headers=candidate_headers, json={
                               "schema_version": "output_transaction_v1", "base_revision_id": artifact["latest_revision_id"],
                               "ops": [{"kind": "set_text", "id": "memo-2-body", "expected_text": "",
                                        "html": "CS-101 needs manager review."}]})
    assert response.status_code == 201, response.text
    assert response.json()["artifact"]["latest_revision"]["format"] == "output_html_v1"
