"""Bundle look validation, frozen session values and the retired accent boundary."""

from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from scripts import aiw_ops  # noqa: F401
from aiw_ops_lib import core, scenario_bundles, scenario_check
from app.content.cowork_look import legacy_accent_look
from app.main import app
from app.repositories.runtime import case_repository, session_repository
from app.schemas.document_look import LookValidationError
from app.schemas.task_families import NewTaskFamilyFlowConfig, TaskFamilyFlowConfig
from app.services.cowork_brief import CoworkBriefError, compute_cowork_brief_from_snapshot
from helpers import create_frozen_session
from scenario_bundle_fixtures import bundle_library, family_row, import_bundle, push, smoke_bundle

__all__ = ["bundle_library"]

ACME_LOOK = {
    "light": {"doc-accent": "#c50f2d", "doc-accent-fill": "#c8102e", "doc-on-accent": "#ffffff"},
    "dark": {"doc-accent": "#f4878f", "doc-accent-fill": "#6b1d25", "doc-on-accent": "#f8e7e8"},
}


@pytest.mark.parametrize("family", [None, "Arial, Helvetica, sans-serif", '"Times New Roman", serif', "A" * 200])
def test_look_normalizes_hex_and_preserves_optional_font_family(family):
    look = deepcopy(ACME_LOOK)
    look["light"]["doc-accent"] = "#C50F2D"
    look["font_family"] = family
    flow = TaskFamilyFlowConfig.model_validate({"look": look})
    expected = {**ACME_LOOK, "font_family": family} if family is not None else ACME_LOOK
    assert flow.model_dump(mode="json")["look"] == expected
    assert look["light"]["doc-accent"] == "#C50F2D"


@pytest.mark.parametrize(("path", "value"), [
    (("dark",), None), (("light",), []), (("light", "doc-accent"), None),
    (("light", "doc-accent"), "red"), (("dark", "doc-accent"), "#abc"),
    (("light", "doc-accent"), "#gg0000"), (("light", "doc-accent"), 123456),
    (("light", "doc-bg"), "#ffffff"), (("density",), "compact"),
    (("font_family",), "url(https://example.test/font)"), (("font_family",), "Arial; color: red"),
    (("font_family",), '"Unclosed'), (("font_family",), '"bad\nfont"'),
    (("font_family",), '"bad\ffont"'),
    (("font_family",), "inherit"), (("font_family",), "a" * 201),
])
def test_invalid_look_values_have_a_named_refusal(path, value):
    look = deepcopy(ACME_LOOK)
    if len(path) == 1:
        look[path[0]] = value
    else:
        look[path[0]][path[1]] = value
    with pytest.raises(ValidationError, match="look_value"):
        TaskFamilyFlowConfig.model_validate({"look": look})


@pytest.mark.parametrize("missing", [("dark",), ("light", "doc-accent-fill")])
def test_missing_look_values_have_a_named_refusal(missing):
    look = deepcopy(ACME_LOOK)
    if len(missing) == 1:
        del look[missing[0]]
    else:
        del look[missing[0]][missing[1]]
    with pytest.raises(ValidationError, match="look_value:" + ":".join(missing)):
        TaskFamilyFlowConfig.model_validate({"look": look})


@pytest.mark.parametrize(("theme", "token", "value", "pair"), [
    ("light", "doc-accent", "#ff9999", "--doc-accent:--doc-bg"),
    ("dark", "doc-accent", "#333333", "--doc-accent:--doc-bg"),
    ("light", "doc-on-accent", "#c8102e", "--doc-on-accent:--doc-accent-fill"),
    # The explicit readability floor passes; this breaks an additional baseline pair.
    ("light", "doc-accent", "#6f6f6f", "--doc-accent:--doc-rule"),
])
def test_look_refuses_low_contrast_with_theme_pair_and_ratio(theme, token, value, pair):
    look = deepcopy(ACME_LOOK)
    look[theme][token] = value
    with pytest.raises(ValidationError, match=f"look_contrast:{theme}:{pair}:") as refused:
        TaskFamilyFlowConfig.model_validate({"look": look})
    message = refused.value.errors()[0]["msg"]
    ratio = float(message.rsplit(":", 1)[1])
    assert 1 <= ratio < 4.5


@pytest.mark.parametrize("name", ["recovery_day_binding", "stored"])
def test_no_look_flow_keeps_its_existing_dump_bytes(name):
    fixture = json.loads((Path(__file__).parent / "fixtures/document_accent_flows.json").read_text())[name]
    flow = TaskFamilyFlowConfig.model_validate(fixture["input"])
    assert flow.model_dump_json() == fixture["dump"]
    assert "look" not in flow.model_dump()


@pytest.mark.parametrize(("setting", "accent", "resolves"), [
    (None, "legacy_red", False),
    ("legacy_red", "legacy_red", True),
    ("legacy_red", "another_red", False),
])
def test_only_the_configured_legacy_accent_resolves(monkeypatch, setting, accent, resolves):
    if setting is None:
        monkeypatch.delenv("AIW_LEGACY_DOCUMENT_ACCENT", raising=False)
    else:
        monkeypatch.setenv("AIW_LEGACY_DOCUMENT_ACCENT", setting)
    if resolves:
        assert legacy_accent_look(accent) == ACME_LOOK
    else:
        with pytest.raises(LookValidationError, match="look_value:document_accent"):
            legacy_accent_look(accent)


def test_frozen_alias_emits_the_original_six_values_without_mutating_the_snapshot(
    client, candidate_headers, monkeypatch,
):
    monkeypatch.setenv("AIW_LEGACY_DOCUMENT_ACCENT", "legacy_red")
    session = create_frozen_session(status="active", policy={"workspace_runtime": "candidate_workspace"})
    snapshot = session.instrument_snapshot
    baseline = compute_cowork_brief_from_snapshot(snapshot)
    assert "look" not in baseline and "document_accent" not in baseline
    snapshot["flow_config"]["document_accent"] = "legacy_red"
    original = deepcopy(snapshot)
    assert compute_cowork_brief_from_snapshot(snapshot) == {**baseline, "look": ACME_LOOK}
    assert snapshot == original
    frozen = session.model_copy(update={"id": uuid4(), "instrument_snapshot": snapshot})
    session_repository.save_session(frozen)
    response = client.get(f"/v1/sessions/{frozen.id}", headers=candidate_headers)
    assert response.status_code == 200, response.text
    assert response.json()["policy"]["cowork_brief"] == {**baseline, "look": ACME_LOOK}


@pytest.mark.parametrize("flow", [{"document_accent": "unknown"}, {"look": {"light": {}}}])
def test_invalid_frozen_look_is_an_explicit_brief_error(client, flow):
    snapshot = create_frozen_session().instrument_snapshot
    snapshot["flow_config"].update(flow)
    with pytest.raises(CoworkBriefError, match="look_value"):
        compute_cowork_brief_from_snapshot(snapshot)


@pytest.mark.parametrize("accent", [None, "legacy_red", "unknown"])
def test_new_flow_refuses_the_retired_accent_key(accent):
    with pytest.raises(ValidationError, match="use flow_config.look"):
        NewTaskFamilyFlowConfig.model_validate({"document_accent": accent})


def test_openapi_exposes_the_look_on_the_session_brief_and_authoring_flow():
    schemas = app.openapi()["components"]["schemas"]
    policy = schemas["SessionDetail"]["properties"]["policy"]["$ref"].rsplit("/", 1)[1]
    brief = schemas[policy]["properties"]["cowork_brief"]["$ref"].rsplit("/", 1)[1]
    assert schemas[brief]["properties"]["look"] == {"$ref": "#/components/schemas/DocumentLook"}
    look = schemas["DocumentLook"]
    assert look["additionalProperties"] is False
    assert set(look["required"]) == {"light", "dark"}
    assert set(look["properties"]) == {"light", "dark", "font_family", "house_style"}
    palette = schemas["LookPalette"]
    assert palette["additionalProperties"] is False
    assert set(palette["required"]) == {"doc-accent", "doc-accent-fill", "doc-on-accent"}


@pytest.mark.parametrize("invalid", ["accent", "look"])
def test_family_create_and_activation_validate_the_look_before_writing(client, admin_headers, invalid):
    from app.services.scenario_manifest import build_draft_payload

    bundle = smoke_bundle()
    flow = bundle["manifest"]["flow_config"]
    if invalid == "accent":
        flow["document_accent"] = "legacy_red"
        reason = "use flow_config.look"
    else:
        flow["look"] = {"light": {}}
        reason = "look_value:light:doc-accent"
    draft = build_draft_payload(bundle["manifest"])
    created = client.post("/v1/business-context/packs/00000000-0000-0000-0000-000000000001/draft-task-family",
                          headers={**admin_headers, "Idempotency-Key": "invalid-look"}, json=draft)
    activation = client.post("/v1/task-families/00000000-0000-0000-0000-000000000001/activate",
                             headers=admin_headers, json={
                                 "variant_count": 1, "authored_content": bundle["manifest"]["authored_content"],
                                 "source_packs": {}, "flow_config": flow, "review_note": "Look validation"})
    for response in (created, activation):
        assert response.status_code == 422, response.text
        assert reason in response.text


def _write_bundle(bundle, root):
    for relative, body in scenario_bundles._render(bundle).items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")


def _launch_scenario(client, admin_headers, scenario_id):
    run = client.post("/v1/assessment-runs", headers=admin_headers, json={
        "title": "Look", "task_family_id": scenario_id, "policy": {"condition_assignment": "fixed"}})
    assert run.status_code == 201, run.text
    participant = client.post(f"/v1/assessment-runs/{run.json()['id']}/participants", headers=admin_headers,
                              json={"participant_label": "Look", "participant_email": "look@example.test"})
    assert participant.status_code == 201, participant.text
    launch = client.post("/v1/assessment-launch", json={"token": participant.json()["start_url"].split("token=", 1)[1]})
    assert launch.status_code == 201, launch.text
    headers = {"Authorization": f"Bearer {launch.json()['access_token']}"}
    return launch.json()["session_id"], headers


def test_valid_look_passes_check_import_push_and_remains_frozen_at_launch(
    client, admin_headers, operator_headers, bundle_library, tmp_path,
):
    bundle = smoke_bundle()
    bundle["manifest"]["flow_config"]["look"] = deepcopy(ACME_LOOK)
    _write_bundle(bundle, tmp_path)
    assert scenario_check.check(SimpleNamespace(dir=tmp_path))["ok"] is True
    imported = import_bundle(client, operator_headers, bundle)
    assert imported.status_code == 201, imported.text
    scenario_id = imported.json()["scenario_id"]
    assert family_row(scenario_id).flow_config["look"] == ACME_LOOK
    bundle["manifest"]["flow_config"]["look"]["font_family"] = "Arial, Helvetica, sans-serif"
    pushed = push(client, operator_headers, scenario_id, bundle)
    assert pushed.status_code == 200 and pushed.json()["applied"], pushed.text
    session_id, headers = _launch_scenario(client, admin_headers, scenario_id)
    url = f"/v1/sessions/{session_id}"
    response = client.get(url, headers=headers)
    assert response.status_code == 200, response.text
    expected = {**ACME_LOOK, "font_family": "Arial, Helvetica, sans-serif"}
    assert response.json()["policy"]["cowork_brief"]["look"] == expected
    family = case_repository.get_task_family(scenario_id)
    case_repository.save_task_family(family.model_copy(update={
        "flow_config": family.flow_config.model_copy(update={"look": None})}))
    assert client.get(url, headers=headers).json()["policy"]["cowork_brief"]["look"] == expected


def test_launch_from_a_stored_accent_family_freezes_look_values(
    client, admin_headers, operator_headers, bundle_library, monkeypatch,
):
    from app.db.session import SessionLocal
    from app.models.instruments import TaskFamilyModel

    monkeypatch.setenv("AIW_LEGACY_DOCUMENT_ACCENT", "legacy_red")
    imported = import_bundle(client, operator_headers)
    assert imported.status_code == 201, imported.text
    scenario_id = imported.json()["scenario_id"]
    # Model a family written before look authoring replaced document_accent.
    with SessionLocal.begin() as db:
        row = db.get(TaskFamilyModel, scenario_id)
        row.flow_config = {**row.flow_config, "document_accent": "legacy_red"}
    session_id, headers = _launch_scenario(client, admin_headers, scenario_id)
    response = client.get(f"/v1/sessions/{session_id}", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["policy"]["cowork_brief"]["look"] == ACME_LOOK
    frozen = session_repository.get_session(session_id).instrument_snapshot["flow_config"]
    assert frozen["look"] == ACME_LOOK
    assert "document_accent" not in frozen


@pytest.mark.parametrize("accent", [None, "unknown", 1])
def test_stored_family_refuses_an_unknown_accent_value(accent):
    with pytest.raises(ValidationError, match="look_value:document_accent"):
        TaskFamilyFlowConfig.model_validate({"document_accent": accent})


@pytest.mark.parametrize("invalid", ["accent", "contrast", "shape"])
def test_bundle_boundaries_refuse_retired_or_invalid_look(
    client, operator_headers, bundle_library, tmp_path, invalid,
):
    initial = import_bundle(client, operator_headers, key="base")
    assert initial.status_code == 201, initial.text
    bundle = smoke_bundle()
    flow = bundle["manifest"]["flow_config"]
    flow["look"] = deepcopy(ACME_LOOK)
    if invalid == "accent":
        flow["document_accent"] = "legacy_red"
        reason = "use flow_config.look"
    elif invalid == "contrast":
        flow["look"]["light"]["doc-accent"] = "#ff9999"
        reason = "look_contrast:light:--doc-accent:--doc-bg:"
    else:
        del flow["look"]["dark"]
        reason = "look_value:dark"
    _write_bundle(bundle, tmp_path)
    with pytest.raises(core.OpsError) as refused:
        scenario_check.check(SimpleNamespace(dir=tmp_path))
    assert refused.value.status == 422 and refused.value.api["error_code"] == "bundle_invalid"
    assert reason in str(refused.value)
    imported = import_bundle(client, operator_headers, bundle, key="invalid", slug="invalid-look")
    pushed = push(client, operator_headers, initial.json()["scenario_id"], bundle)
    for response in (imported, pushed):
        assert response.status_code == 422 and response.json()["error_code"] == "bundle_invalid", response.text
        assert reason in response.json()["detail"]
