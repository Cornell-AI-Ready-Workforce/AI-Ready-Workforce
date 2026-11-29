from copy import deepcopy
from types import SimpleNamespace

import pytest

from scripts import aiw_ops  # noqa: F401
from aiw_ops_lib import core, scenario_check
from app.db.session import SessionLocal
from app.main import app
from app.models.jobs import JobRunModel
from app.repositories.runtime import case_repository, session_repository
from app.schemas.intake import IntakeDraftTaskFamilyRequest
from app.schemas.task_families import TaskFamilyActivationRequest
from app.services.cowork_brief import compute_cowork_brief_from_snapshot
from app.services.jobs import process_jobs_until_empty
from app.services.scenario_manifest import build_draft_payload, build_intake_payload
from authored_manifest_files import activation_unit
from scenario_bundle_fixtures import BUNDLES, bundle_library, family_row, import_bundle, push, revisions, smoke_bundle
from test_document_look import _launch_scenario, _write_bundle
from test_house_style import HOUSE_LOOK

__all__ = ["bundle_library"]


def test_house_style_reaches_authoring_models_and_manifest_check(tmp_path):
    bundle = smoke_bundle()
    manifest = bundle["manifest"]
    manifest["flow_config"]["look"] = deepcopy(HOUSE_LOOK)
    draft = IntakeDraftTaskFamilyRequest.model_validate(build_draft_payload(manifest))
    assert draft.model_dump(mode="json")["flow_config"]["look"] == HOUSE_LOOK
    activation = TaskFamilyActivationRequest.model_validate({
        "variant_count": manifest["variant_intent"]["variant_count"],
        "authored_content": manifest["authored_content"], "source_packs": bundle["materials"],
        "flow_config": manifest["flow_config"], "review_note": "Look validation",
    })
    assert activation.model_dump(mode="json")["flow_config"]["look"] == HOUSE_LOOK
    _write_bundle(bundle, tmp_path)
    assert scenario_check.check(SimpleNamespace(dir=tmp_path))["ok"] is True


def test_new_family_draft_and_activation_store_house_style(client, admin_headers):
    bundle = smoke_bundle()
    manifest = bundle["manifest"]
    manifest["flow_config"]["look"] = deepcopy(HOUSE_LOOK)
    intake = client.post("/v1/business-context/packs", headers=admin_headers,
                         json=build_intake_payload(manifest))
    assert intake.status_code == 201, intake.text
    accepted = client.post(f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
                           headers={**admin_headers, "Idempotency-Key": "house-style-draft"},
                           json=build_draft_payload(manifest))
    assert accepted.status_code == 202, accepted.text
    job_id = accepted.json()["job_id"]
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        assert job.request_payload["flow_config"]["look"] == HOUSE_LOOK
    process_jobs_until_empty()
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        assert job.status == "completed", (job.error_code, job.error_detail)
        family_id = job.result_payload["task_family"]["id"]
    assert family_row(family_id).flow_config["look"] == HOUSE_LOOK
    stored = case_repository.get_task_family(family_id)
    assert stored is not None
    case_repository.save_task_family(stored.model_copy(update={"status": "published"}))
    activation = {
        "variant_count": manifest["variant_intent"]["variant_count"],
        "authored_content": manifest["authored_content"], "source_packs": bundle["materials"],
        "flow_config": deepcopy(manifest["flow_config"]), "review_note": "Look validation",
    }
    activation["flow_config"]["look"]["house_style"]["cell_highlights"] = []
    activation_unit(family_id, activation)
    activated = client.post(f"/v1/task-families/{family_id}/activate", headers=admin_headers, json=activation)
    assert activated.status_code == 200, activated.text
    expected = activation["flow_config"]["look"]
    assert activated.json()["flow_config"]["look"] == expected
    assert family_row(family_id).flow_config["look"] == expected


def test_house_style_passes_bundle_lifecycle_and_stays_frozen_in_session_detail(
    client, admin_headers, operator_headers, bundle_library,
):
    bundle = smoke_bundle()
    bundle["manifest"]["flow_config"]["look"] = deepcopy(HOUSE_LOOK)
    imported = import_bundle(client, operator_headers, bundle)
    assert imported.status_code == 201, imported.text
    scenario_id = imported.json()["scenario_id"]
    assert family_row(scenario_id).flow_config["look"] == HOUSE_LOOK
    assert case_repository.get_task_family(scenario_id).flow_config.model_dump(mode="json")["look"] == HOUSE_LOOK
    bundle["manifest"]["flow_config"]["look"]["house_style"]["cell_highlights"][0]["text"] = "PTO DAY"
    expected = deepcopy(bundle["manifest"]["flow_config"]["look"])
    pushed = push(client, operator_headers, scenario_id, bundle)
    assert pushed.status_code == 200 and pushed.json()["applied"], pushed.text
    assert family_row(scenario_id).flow_config["look"] == expected
    session_id, headers = _launch_scenario(client, admin_headers, scenario_id)
    snapshot = session_repository.get_session(session_id).instrument_snapshot
    assert snapshot["flow_config"]["look"] == expected
    assert compute_cowork_brief_from_snapshot(snapshot)["look"] == expected
    detail = client.get(f"/v1/sessions/{session_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["policy"]["cowork_brief"]["look"] == expected
    reverted = client.post(f"{BUNDLES}/{scenario_id}/revert", headers=operator_headers,
                           json={"version": 1, "expected_version": 2})
    assert reverted.status_code == 200 and reverted.json()["applied"], reverted.text
    assert family_row(scenario_id).flow_config["look"] == HOUSE_LOOK
    assert case_repository.get_task_family(scenario_id).flow_config.model_dump(mode="json")["look"] == HOUSE_LOOK
    history = revisions(scenario_id)
    assert history[2].reverted_from_version == 1 and history[2].bundle == history[0].bundle
    assert client.get(f"/v1/sessions/{session_id}", headers=headers).json()["policy"]["cowork_brief"]["look"] == expected


def _invalid_bundle(invalid):
    bundle = smoke_bundle()
    look = deepcopy(HOUSE_LOOK)
    if invalid == "shape":
        look["house_style"]["cell_highlights"][0]["accent_text"] = False
        reason = "look_value:house_style:cell_highlights:0"
    else:
        look["house_style"]["cell_highlights"][0]["fill"]["dark"] = "#ebe9e4"
        reason = "look_contrast:dark:--doc-fg:cell_highlights[0]:1.00"
    bundle["manifest"]["flow_config"]["look"] = look
    return bundle, reason


@pytest.mark.parametrize("invalid", ["shape", "contrast"])
def test_manifest_check_returns_the_named_house_style_refusal(tmp_path, invalid):
    bundle, reason = _invalid_bundle(invalid)
    _write_bundle(bundle, tmp_path)
    with pytest.raises(core.OpsError) as refused:
        scenario_check.check(SimpleNamespace(dir=tmp_path))
    assert refused.value.status == 422 and refused.value.api["error_code"] == "bundle_invalid"
    assert reason in str(refused.value)


@pytest.mark.parametrize("invalid", ["shape", "contrast"])
def test_bundle_import_and_push_return_the_named_house_style_refusal(
    client, operator_headers, bundle_library, invalid,
):
    initial = import_bundle(client, operator_headers)
    assert initial.status_code == 201, initial.text
    bundle, reason = _invalid_bundle(invalid)
    imported = import_bundle(client, operator_headers, bundle, key="invalid-house", slug="invalid-house")
    pushed = push(client, operator_headers, initial.json()["scenario_id"], bundle)
    for response in (imported, pushed):
        assert (response.status_code, response.json()["error_code"]) == (422, "bundle_invalid"), response.text
        assert reason in response.json()["detail"]


def test_house_style_contracts_are_closed_and_exposed_in_openapi():
    schemas = app.openapi()["components"]["schemas"]
    look = schemas["DocumentLook"]
    assert look["properties"]["house_style"]["$ref"] == "#/components/schemas/HouseStyle"
    assert "house_style" not in look["required"]
    style = schemas["HouseStyle"]
    assert style["additionalProperties"] is False
    assert set(style["properties"]) == {"cell_highlights"}
    highlights = style["properties"]["cell_highlights"]
    assert highlights["maxItems"] == 12
    assert highlights["items"] == {"$ref": "#/components/schemas/CellHighlight"}
    rule = schemas["CellHighlight"]
    assert rule["additionalProperties"] is False
    assert set(rule["required"]) == {"match", "text"}
    assert set(rule["properties"]) == {"match", "text", "fill", "accent_text"}
    assert rule["properties"]["match"]["enum"] == ["equals", "starts_with"]
    assert rule["properties"]["accent_text"]["const"] is True
    assert rule["properties"]["text"]["minLength"] == 1
    assert rule["properties"]["text"]["maxLength"] == 80
    fill = schemas["CellHighlightFill"]
    assert fill["additionalProperties"] is False
    assert set(fill["properties"]) == set(fill["required"]) == {"light", "dark"}
