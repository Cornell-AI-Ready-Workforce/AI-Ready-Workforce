"""Every scoring protocol other than steps_v1 is retired: each path that could write a new score refuses, and a
family publishes or activates only with steps_v1 and a scoring unit that the live scorer scores."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import yaml

from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.repositories.runtime import case_repository, session_repository
from app.services import jobs, score_job, steps_scoring
from app.services.job_errors import job_error_code, job_error_detail, stored_job_error_detail
from bound_family import STUDY1_BINDING
from helpers import create_frozen_session, create_validated_case, ensure_job_run, valid_publish_payload
from retired_rows import MOVES, RETIRED, detail, label, plant_family_protocol
from scenario_bundle_fixtures import bundle_library, family_row, import_bundle, imported, push, smoke_bundle  # noqa: F401
from test_authored_manifest_generation import _authored_content, _load_script, _TestPipelineClient, _write_manifest
from test_generator_intake_to_draft import _intake_payload

# The retired values that a request can name: every stored kind except the missing key.
NAMED = [protocol for protocol in RETIRED if protocol is not None]


def _session(protocol: str | None, status: str = "submitted", *, json_null: bool = False):
    base = create_frozen_session(status=status, final_response="Done")
    snapshot = deepcopy(base.instrument_snapshot)
    flow = snapshot.setdefault("flow_config", {})
    flow.pop("scoring_protocol", None)
    flow |= {} if protocol is None and not json_null else {"scoring_protocol": protocol}
    session = base.model_copy(update={"id": uuid4(), "instrument_snapshot": snapshot})
    session_repository.save_session(session)
    return session


def _running_job(session) -> JobRunModel:
    job_id = ensure_job_run(uuid4(), session_id=session.id, attempt_count=1)
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        job.request_payload = {"session_id": str(session.id), "mode": "live"}
        db.commit()
        db.refresh(job)
        db.expunge(job)
    return job


# The frozen kinds: every stored kind, a JSON null (unset, as a missing key) and an empty string (a stored value
# that prints itself, so the job detail keeps the colon).
FROZEN = [(protocol, False) for protocol in RETIRED] + [(None, True), ("", False)]


@pytest.mark.parametrize(("protocol", "json_null"), FROZEN,
                         ids=[*map(label, RETIRED), "json_null", "empty_string"])
def test_a_retired_protocol_score_job_fails_permanently_before_any_model_call(client, monkeypatch, protocol, json_null):
    def no_model_call(*_args, **_kwargs):
        raise AssertionError("a retired protocol reached the scorer")

    monkeypatch.setattr(steps_scoring, "score_steps", no_model_call)
    session = _session(protocol, json_null=json_null)

    with pytest.raises(ValueError) as raised:
        score_job._handle_score_session(_running_job(session))

    assert str(raised.value) == detail(protocol, dump=True)
    assert job_error_code(raised.value) == "scoring_protocol_retired"
    error_detail = job_error_detail(raised.value)
    assert error_detail.startswith(f"{detail(protocol, dump=True)};")
    assert stored_job_error_detail(error_detail).startswith(f"{detail(protocol, dump=True)};")
    code = jobs._classify_error(raised.value)
    assert code == "validation_error"
    assert jobs._is_permanent_job_error("score", code, error_detail) is True
    assert session_repository.get_session(session.id).status == "submitted"


@pytest.mark.parametrize("protocol", RETIRED, ids=label)
def test_a_stored_family_of_any_retired_kind_lists_and_never_reads_as_steps_v1(client, admin_headers, protocol):
    family_id = create_frozen_session(status="scored").task_family_id
    plant_family_protocol(family_id, protocol=protocol)

    listed = client.get("/v1/task-families", headers=admin_headers)
    read = client.get(f"/v1/task-families/{family_id}", headers=admin_headers)

    assert (listed.status_code, read.status_code) == (200, 200), listed.text + read.text
    served = next(item for item in listed.json()["items"] if item["id"] == str(family_id))
    for body in (served, read.json()):
        assert body["flow_config"].get("scoring_protocol") == protocol


# This route is absent, so routing cannot depend on the stored protocol or payload mode.
@pytest.mark.parametrize("protocol,mode", [
    pytest.param(MOVES, "fixture", id="fixture-moves_v1"),
    pytest.param("steps_v1", "live", id="live-steps_v1"),
])
def test_the_staff_score_endpoint_is_gone_and_submits_no_job(client, reviewer_headers, protocol, mode):
    # L539: steps_v1 runs only live scoring, so no staff score mode is left and nothing repoints score_job_id.
    session = _session(protocol, status="scored")
    with SessionLocal() as db:
        jobs_before = db.query(JobRunModel).count()

    response = client.post(
        f"/v1/sessions/{session.id}/score",
        headers={**reviewer_headers, "Idempotency-Key": f"gone-{label(protocol)}-{mode}"},
        json={"mode": mode},
    )

    assert response.status_code == 404, response.text
    with SessionLocal() as db:
        assert db.query(JobRunModel).count() == jobs_before


def _published_minted_family(client, admin_headers, tmp_path: Path):
    authored_content = _authored_content()
    manifest_path = _write_manifest(tmp_path, generation_mode="authored", authored_content=authored_content)
    manifest = yaml.safe_load(manifest_path.read_text())
    # Each case sends its own protocol and binding at activation.
    for key in ("scoring_protocol", "scoring_binding"):
        manifest["flow_config"].pop(key)
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=False))
    minted = _load_script("mint_variant").mint_variant(
        manifest_path=manifest_path,
        # The family stays without a unit: each case checks the activation of a family without one.
        client=_TestPipelineClient(client, admin_headers, unit=False),
        poll_deadline_seconds=30.0,
        poll_interval=0.01,
    )
    family_id = UUID(minted["task_family_id"])
    stored = case_repository.get_task_family(family_id)
    case_repository.save_task_family(stored.model_copy(update={"status": "published"}))
    flow_config = manifest["flow_config"]

    def activate(changes: dict):
        return client.post(
            f"/v1/task-families/{family_id}/activate",
            headers=admin_headers,
            json={
                "variant_count": 5,
                "authored_content": authored_content,
                "flow_config": {**flow_config, **changes},
                "source_packs": _load_script("curation_sync").load_material_groups(tmp_path / "materials"),
                "review_note": "Named operator approved the complete family.",
            },
        )

    return family_id, activate


# A flow config that names no protocol is steps_v1. The package binding scores only sessions frozen without a unit.
@pytest.mark.parametrize("changes", [{}, {"scoring_binding": STUDY1_BINDING}], ids=["unbound", "package-binding"])
def test_activation_refuses_a_family_without_a_scoring_unit(client, admin_headers, tmp_path: Path, changes):
    family_id, activate = _published_minted_family(client, admin_headers, tmp_path)
    # The intake draft named no protocol, so the new family stores steps_v1 with no binding.
    assert case_repository.get_task_family(family_id).flow_config.scoring_protocol == "steps_v1"

    response = activate(changes)

    assert (response.status_code, response.json()["detail"]) == (400, "scoring_unit_required"), response.text
    assert case_repository.get_task_family(family_id).version == 1


@pytest.mark.parametrize("protocol", NAMED)
def test_activation_refuses_a_retired_protocol_at_the_request_schema(client, admin_headers, tmp_path: Path, protocol):
    family_id, activate = _published_minted_family(client, admin_headers, tmp_path)

    response = activate({"scoring_protocol": protocol})

    _assert_named_refusal(response, protocol)
    assert case_repository.get_task_family(family_id).version == 1


def _assert_named_refusal(response, protocol):
    # The request schema accepts steps_v1 only; any other string answers the named code (L541).
    assert response.status_code == 422, response.text
    assert (response.json()["error_code"], response.json()["detail"]) == (
        "scoring_protocol_retired", f"scoring_protocol_retired:{protocol}")


def _draft(client, admin_headers, protocol, key: str):
    pack = client.post("/v1/business-context/packs", headers=admin_headers, json=_intake_payload()).json()
    return client.post(
        f"/v1/business-context/packs/{pack['id']}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": key},
        json={"variant_count": 5, "flow_config": {"scoring_protocol": protocol}},
    )


@pytest.mark.parametrize("protocol", NAMED)
def test_an_intake_draft_naming_a_retired_protocol_is_refused_before_a_job(client, admin_headers, protocol):
    with SessionLocal() as db:
        jobs_before = db.query(JobRunModel).count()

    response = _draft(client, admin_headers, protocol, f"retired-{protocol}")

    _assert_named_refusal(response, protocol)
    with SessionLocal() as db:
        assert db.query(JobRunModel).count() == jobs_before


def test_an_intake_draft_with_a_protocol_that_is_not_a_string_gets_the_generic_422(client, admin_headers):
    response = _draft(client, admin_headers, {"name": MOVES}, "retired-object")

    assert response.status_code == 422, response.text
    assert (response.json()["error_code"], response.json()["detail"]) == ("validation_error", "Request validation failed")


def test_a_case_generated_family_without_a_unit_is_refused_at_publish(client, admin_headers):
    case_id = create_validated_case(
        client,
        headers=admin_headers,
        json={
            "title": "Scenario",
            "scenario": "Analyze KPI changes.",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["copilot"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["copilot"],
        },
    ).json()["id"]
    job_id = client.post(
        f"/v1/cases/{case_id}/generate", headers={**admin_headers, "Idempotency-Key": "unbound"}
    ).json()["job_id"]
    jobs.process_jobs_until_empty()
    family_id = client.get(f"/v1/jobs/{job_id}/result", headers=admin_headers).json()["result"]["task_family"]["id"]
    client.post(
        f"/v1/task-families/{family_id}/review",
        headers=admin_headers,
        json={"decision": "approve", "review_note": "ready"},
    )

    refused = client.post(f"/v1/task-families/{family_id}/publish", headers=admin_headers, json=valid_publish_payload())

    assert refused.status_code == 409, refused.text
    assert (refused.json()["error_code"], refused.json()["detail"]) == ("scoring_unit_required", "scoring_unit_required")
    # A family the generator makes without a request flow config is steps_v1 with no binding and no unit.
    family = case_repository.get_task_family(UUID(family_id))
    assert (family.status, family.flow_config.scoring_protocol, family.flow_config.scoring_binding,
            family.scoring_unit) == ("approved", "steps_v1", None, None)


def _unbound(protocol: str | None) -> dict:
    bundle = smoke_bundle()
    # Without its unit and binding: the manifest schema refuses a retired protocol first.
    del bundle["scoring"]
    flow_config = bundle["manifest"]["flow_config"]
    flow_config.pop("scoring_binding")
    flow_config.pop("scoring_protocol")
    if protocol is not None:
        flow_config["scoring_protocol"] = protocol
    return bundle


RETIRED_OR_UNBOUND = [
    # The manifest schema accepts steps_v1 only (L541).
    *[(protocol, "bundle_invalid", "Input should be 'steps_v1'") for protocol in NAMED],
    (None, "scoring_unit_required", "scoring_unit_required"),
]


@pytest.mark.usefixtures("bundle_library")
@pytest.mark.parametrize("protocol,code,detail", RETIRED_OR_UNBOUND)
def test_a_bundle_import_refuses_a_flow_config_without_live_scoring(client, operator_headers, protocol, code, detail):
    for dry_run in (True, False):
        refused = import_bundle(client, operator_headers, _unbound(protocol), dry_run=dry_run)
        assert (refused.status_code, refused.json()["error_code"]) == (422, code), refused.text
        assert detail in refused.json()["detail"]


@pytest.mark.usefixtures("bundle_library")
@pytest.mark.parametrize("protocol,code,detail", RETIRED_OR_UNBOUND)
def test_a_bundle_push_refuses_a_flow_config_without_live_scoring(client, operator_headers, protocol, code, detail):
    scenario_id = imported(client, operator_headers)

    refused = push(client, operator_headers, scenario_id, _unbound(protocol))

    assert (refused.status_code, refused.json()["error_code"]) == (422, code), refused.text
    assert detail in refused.json()["detail"]
    assert family_row(scenario_id).version == 1
