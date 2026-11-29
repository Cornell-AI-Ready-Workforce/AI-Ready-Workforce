from __future__ import annotations

import copy
from datetime import datetime, timezone

import pytest
from uuid import UUID

from app.schemas.source_packs import SourcePackMaterial
from app.repositories.runtime import case_repository, source_pack_repository
from app.repositories.store import store
from authored_manifest_files import activation_unit, first_attempt_only, unit_client
from test_authored_manifest_generation import _authored_content, _write_manifest


@pytest.fixture
def authored_activation(client, admin_headers, tmp_path):
    from scripts.mint_variant import mint_variant, load_manifest
    from scripts.curation_sync import load_material_groups

    path = _write_manifest(tmp_path, generation_mode="authored",
        authored_content=_authored_content(("attempt_1", "attempt_2")),
        attempt_keys=("attempt_1", "attempt_2"))
    manifest = load_manifest(path)
    minted = mint_variant(manifest_path=path, client=unit_client(client, admin_headers, path),
        poll_deadline_seconds=30.0, poll_interval=0.01)
    family = case_repository.get_task_family(UUID(minted["task_family_id"]))
    family = family.model_copy(update={"status": "published", "validity_review": {"approved": True}})
    case_repository.save_task_family(family)
    payload = {"variant_count": 5, "authored_content": manifest["authored_content"],
        "flow_config": manifest["flow_config"],
        "source_packs": load_material_groups(tmp_path / "materials"), "review_note": "Named operator review."}
    payload["flow_config"].update(coaching_topics=["queue priority"],
        coaching_sources={"queue priority": "inputs/policy.md"}, coaching_checks={"queue priority": 1})
    for attempt in family.flow_config.attempts:
        pack = source_pack_repository.get_pack(attempt.source_pack_id)
        source_pack_repository.save_pack(pack.model_copy(update={
            "materials": [SourcePackMaterial.model_validate(item) for item in payload["source_packs"][attempt.key]],
            "status": "approved", "approved_by": "original_reviewer",
        }))
    return family, payload, path


def active_rows(family):
    return {"family": store.task_families.get(family.id), "rubric": store.rubrics.get(family.rubric_id),
        "packs": [store.source_packs.get(attempt.source_pack_id) for attempt in family.flow_config.attempts],
        "audits": list(store.audit_logs)}


def test_lifecycle_update_preserves_concurrent_activation(authored_activation, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, current_thread
    from time import monotonic, sleep

    from sqlalchemy import text

    from app.api.v1.endpoints import task_families
    from app.core.principal_context import PrincipalContext, with_principal
    from app.core.security import UserContext
    from app.schemas.cases import Rubric
    from app.schemas.task_families import TaskFamilyActivationRequest, TaskFamilyLifecycleUpdateRequest

    family, payload, _ = authored_activation
    swapped = Rubric.model_validate(store.rubrics[family.rubric_id]).model_copy(update={"id": UUID(int=42)})
    case_repository.save_rubric(swapped, owner_tenant_id="tenant_a")
    payload["flow_config"]["attempts"][1].update(rubric_behavior="swapped", rubric_id=str(swapped.id))
    payload["authored_content"]["attempts"]["attempt_1"]["variants"][0]["prompt"] += "\nExplain your priorities."
    payload["authored_content"]["rubric"]["dimensions"][0]["anchor"] = "Activated delegation anchor."
    user = UserContext(role="admin", user_id="admin_1", organization_id="tenant_a", org_slug="tenant-a")
    read_done, resume_lifecycle, activation_started = Event(), Event(), Event()
    backend_pids = {}
    get_in_session = store.task_families.get_in_session

    def pause_lifecycle_read(db, key, *args, **kwargs):
        name = current_thread().name
        if name.startswith("activation"):
            backend_pids["activation"] = db.scalar(text("SELECT pg_backend_pid()"))
            activation_started.set()
        result = get_in_session(db, key, *args, **kwargs)
        if name.startswith("lifecycle"):
            backend_pids["lifecycle"] = db.scalar(text("SELECT pg_backend_pid()"))
            read_done.set()
            assert resume_lifecycle.wait(10), "lifecycle read was not released"
        return result

    def call(endpoint, request):
        with with_principal(PrincipalContext(tenant_id="tenant_a", user_id=user.user_id,
                actor_type="staff", roles=("admin",))):
            return endpoint(family.id, request, user)

    monkeypatch.setattr(store.task_families, "get_in_session", pause_lifecycle_read)
    with ThreadPoolExecutor(thread_name_prefix="lifecycle") as lifecycle_pool, \
            ThreadPoolExecutor(thread_name_prefix="activation") as activation_pool:
        lifecycle = lifecycle_pool.submit(call, task_families.update_task_family_lifecycle,
            TaskFamilyLifecycleUpdateRequest(template_lifecycle_status="deprecated", change_reason="Owner review."))
        try:
            assert read_done.wait(10), "lifecycle never read the family"
            activation = activation_pool.submit(call, task_families.activate_published_task_family,
                TaskFamilyActivationRequest.model_validate(payload))
            assert activation_started.wait(10), "activation never read the family"
            deadline = monotonic() + 5
            with store._tenant_session_factory() as db:
                while not activation.done():
                    blockers = db.scalar(text("SELECT pg_blocking_pids(:pid)"), {"pid": backend_pids["activation"]})
                    if backend_pids["lifecycle"] in blockers:
                        break
                    assert monotonic() < deadline, "activation neither committed nor waited on lifecycle's lock"
                    sleep(0.01)
            # Unlocked reads allow activation to commit here; locked reads serialize it after lifecycle.
        finally:
            resume_lifecycle.set()
        lifecycle.result(timeout=10)
        activated = activation.result(timeout=10)

    persisted = case_repository.get_task_family(family.id)
    assert persisted.version == 2
    assert persisted.activated_at > family.activated_at
    assert persisted.model_dump(mode="json", exclude={"rubric"}) == {
        **activated.model_dump(mode="json", exclude={"rubric"}), "template_lifecycle_status": "deprecated",
    }
    assert case_repository.get_rubric(persisted.rubric_id) == activated.rubric
    lifecycle_audits = [entry for entry in store.audit_logs if entry["resource_type"] == "task_family_lifecycle"]
    assert len(lifecycle_audits) == 1
    assert lifecycle_audits[0]["metadata"] == {
        "template_lifecycle_status": "deprecated", "change_reason": "Owner review.",
    }


def test_activation_replaces_all_components_and_preserves_sessions(client, admin_headers, authored_activation):
    family, payload, _ = authored_activation
    assert family.version == 1
    assert family.activated_at.tzinfo is not None
    assert family.activated_at <= datetime.now(timezone.utc)
    before = client.post("/v1/sessions", headers=admin_headers,
        json={"task_family_id": str(family.id), "candidate_id": "before"})
    assert before.status_code == 201, before.text
    frozen = store.sessions[UUID(before.json()["id"])]["instrument_snapshot"]
    payload["authored_content"]["rubric"]["dimensions"][0]["anchor"] = "Updated delegation anchor."
    response = client.post(f"/v1/task-families/{family.id}/activate", headers=admin_headers, json=payload)
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["version"] == 2
    assert datetime.fromisoformat(updated["activated_at"]) > family.activated_at
    assert frozen["task_family"]["family_version"] == 1
    assert datetime.fromisoformat(frozen["task_family"]["family_activated_at"]) == family.activated_at
    assert updated["status"] == "published"
    assert updated["validity_review"] == family.validity_review
    assert [item["id"] for item in updated["variants"]] == [str(item.id) for item in family.variants]
    assert updated["flow_config"]["coaching_checks"] == {"queue priority": 1}
    assert store.rubrics[family.rubric_id]["owner_tenant_id"] == "tenant_a"
    for attempt in family.flow_config.attempts:
        pack = source_pack_repository.get_pack(attempt.source_pack_id)
        assert [m.model_dump(mode="json") for m in pack.materials] == payload["source_packs"][attempt.key]
        assert pack.approved_by == "admin_1"
    assert store.sessions[UUID(before.json()["id"])]["instrument_snapshot"] == frozen
    audit = list(store.audit_logs)[-1]
    assert audit["action"] == "activate"
    assert audit["metadata"]["version"] == 2
    assert datetime.fromisoformat(audit["metadata"]["activated_at"]) == datetime.fromisoformat(updated["activated_at"])
    after = client.post("/v1/sessions", headers=admin_headers,
        json={"task_family_id": str(family.id), "candidate_id": "after"})
    assert after.status_code == 201, after.text
    new_snapshot = copy.deepcopy(store.sessions[UUID(after.json()["id"])]["instrument_snapshot"])
    assert new_snapshot["task_family"]["family_version"] == 2
    assert datetime.fromisoformat(new_snapshot["task_family"]["family_activated_at"]) == datetime.fromisoformat(updated["activated_at"])
    repeated = client.post(f"/v1/task-families/{family.id}/activate", headers=admin_headers, json=payload)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["version"] == 3
    assert datetime.fromisoformat(repeated.json()["activated_at"]) > datetime.fromisoformat(updated["activated_at"])
    assert store.sessions[UUID(after.json()["id"])]["instrument_snapshot"] == new_snapshot
    assert store.sessions[UUID(before.json()["id"])]["instrument_snapshot"] == frozen


@pytest.mark.parametrize("invalid,error", [
    ("missing_pack", "activation_source_pack_attempts_mismatch"),
    ("empty_pack", "source_pack_materials_required"),
    ("rubric", "rubric_dimension"),
    ("reference", "variant_prompt_material_not_found"),
    ("capability", "coaching_source_not_read_only_artifact"),
    ("template", "assessment_template_not_found:unknown-template"),
    ("primary_source", "cowork_brief_primary_source_multiple"),
])
def test_invalid_activation_preserves_active_family(client, admin_headers, authored_activation, invalid, error):
    family, payload, _ = authored_activation
    if invalid == "missing_pack":
        payload["source_packs"].pop("attempt_2")
    elif invalid == "empty_pack":
        payload["source_packs"]["attempt_2"] = []
    elif invalid == "rubric":
        payload["authored_content"]["rubric"]["dimensions"][0]["score_bands"] = {}
    elif invalid == "reference":
        payload["authored_content"]["attempts"]["attempt_2"]["variants"][0]["prompt"] += " Read missing.txt."
    elif invalid == "capability":
        payload["flow_config"]["coaching_sources"]["queue priority"] = "missing.md"
    elif invalid == "primary_source":
        for material in payload["source_packs"]["attempt_2"][:2]:
            material["metadata"].update(primary_source=True, primary_source_label="Source")
    else:
        payload["flow_config"]["attempts"][1]["assessment_template_id"] = "unknown-template"
    before = copy.deepcopy(active_rows(family))
    response = client.post(f"/v1/task-families/{family.id}/activate", headers=admin_headers, json=payload)
    assert response.status_code == 400, response.text
    assert error in response.json()["detail"]
    assert active_rows(family) == before
    persisted = case_repository.get_task_family(family.id)
    assert persisted.version == family.version
    assert persisted.activated_at == family.activated_at


@pytest.mark.parametrize("launch", ["session", "preview"])
def test_unknown_template_fails_at_launch(client, admin_headers, launch):
    from helpers import create_candidate_workspace_family
    family = create_candidate_workspace_family()
    attempt = family.flow_config.attempts[0].model_copy(update={"assessment_template_id": "unknown-template"})
    family.flow_config.attempts = [attempt]
    case_repository.save_task_family(family)
    if launch == "session":
        response = client.post("/v1/sessions", headers=admin_headers,
            json={"task_family_id": str(family.id), "candidate_id": "unknown-template"})
    else:
        response = client.post(f"/v1/task-families/{family.id}/preview-session", headers=admin_headers)
    assert response.status_code == 409, response.text
    assert "assessment_template_not_found:unknown-template" in response.json()["detail"]


@pytest.mark.parametrize("component", ["task_families", "source_packs", "audit_logs"])
def test_activation_component_failure_rolls_back(client, admin_headers, authored_activation, monkeypatch, component):
    family, payload, _ = authored_activation
    before = copy.deepcopy(active_rows(family))
    target = getattr(store, component)
    method = "append_in_session" if component == "audit_logs" else "set_in_session"
    original = getattr(target, method)

    def fail_after_write(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("injected component failure")

    monkeypatch.setattr(target, method, fail_after_write)
    with pytest.raises(RuntimeError, match="injected component failure"):
        client.post(f"/v1/task-families/{family.id}/activate", headers=admin_headers, json=payload)
    assert active_rows(family) == before
    persisted = case_repository.get_task_family(family.id)
    assert persisted.version == family.version
    assert persisted.activated_at == family.activated_at


@pytest.mark.parametrize("launch", ["session", "preview", "run"])
def test_session_read_during_activation_is_one_snapshot(client, admin_headers, authored_activation, monkeypatch, launch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    family, payload, _ = authored_activation
    # Begin with a validated, coherent old family.
    first = client.post(f"/v1/task-families/{family.id}/activate", headers=admin_headers, json=payload)
    assert first.status_code == 200, first.text
    run_id = None
    if launch == "run":
        run = client.post("/v1/assessment-runs", headers=admin_headers,
            json={"title": "Concurrent activation", "task_family_id": str(family.id)})
        assert run.status_code == 201, run.text
        run_id = run.json()["id"]
    requests = {}
    for name in ("old", "racing", "new"):
        if launch == "session":
            requests[name] = ("/v1/sessions", {"headers": admin_headers,
                "json": {"task_family_id": str(family.id), "candidate_id": name}})
        elif launch == "preview":
            requests[name] = (f"/v1/task-families/{family.id}/preview-session", {"headers": admin_headers})
        else:
            participant = client.post(f"/v1/assessment-runs/{run_id}/participants", headers=admin_headers,
                json={"participant_label": name, "participant_email": f"{name}@example.test"})
            assert participant.status_code == 201, participant.text
            token = participant.json()["start_url"].split("token=", 1)[1]
            requests[name] = ("/v1/assessment-launch", {"json": {"token": token}})

    def launch_session(name):
        path, kwargs = requests[name]
        response = client.post(path, **kwargs)
        assert response.status_code == 201, response.text
        return UUID(response.json()["id" if launch == "session" else "session_id"])

    old_snapshot = store.sessions[launch_session("old")]["instrument_snapshot"]
    payload["authored_content"]["attempts"]["attempt_1"]["variants"][0]["prompt"] += " Explain the revised decision."
    payload["authored_content"]["rubric"]["dimensions"][0]["anchor"] = "Revised anchor."
    payload["source_packs"]["attempt_1"][0]["content"] = "Revised source."
    payload["flow_config"]["coaching_checks"] = {"queue priority": 2}
    from app.services.simulation_runtime import ASSESSMENT_CORE_TASK_TEMPLATE_ID
    payload["flow_config"]["attempts"][0]["assessment_template_id"] = ASSESSMENT_CORE_TASK_TEMPLATE_ID
    family_read, activated = Event(), Event()
    original = store.task_families.get_in_session

    def pause_after_family(db, key, default=None, **kwargs):
        result = original(db, key, default, **kwargs)
        if db.connection().get_isolation_level() == "REPEATABLE READ" and not family_read.is_set():
            family_read.set()
            assert activated.wait(15), "activation did not commit during the reader transaction"
        return result

    monkeypatch.setattr(store.task_families, "get_in_session", pause_after_family)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(launch_session, "racing")
        assert family_read.wait(15)
        try:
            response = client.post(f"/v1/task-families/{family.id}/activate", headers=admin_headers, json=payload)
            assert response.status_code == 200, response.text
        finally:
            activated.set()
        racing = future.result(timeout=20)
    racing_snapshot = store.sessions[racing]["instrument_snapshot"]
    for snapshot in (old_snapshot, racing_snapshot):
        snapshot["case"].pop("updated_at")
        snapshot["case"]["blueprint_validation"].pop("validated_at")
    assert racing_snapshot == old_snapshot
    new = store.sessions[launch_session("new")]["instrument_snapshot"]
    assert new["task_prompt"] != old_snapshot["task_prompt"]
    assert new["rubric"] != old_snapshot["rubric"]
    assert new["pack"] != old_snapshot["pack"]
    assert new["flow_config"] != old_snapshot["flow_config"]
    assert new["assessment_template_id"] == ASSESSMENT_CORE_TASK_TEMPLATE_ID
    assert new["simulation_spec"] != old_snapshot["simulation_spec"]


@pytest.mark.parametrize("role", ["hiring_manager", "candidate"])
def test_activation_requires_admin(client, authored_activation, role):
    from tests_tenancy_postgres.staff_identity import provisioned_access_token
    family, payload, _ = authored_activation
    token = provisioned_access_token(role=role, user_id="not_admin", tenant_id="tenant_a").access_token
    response = client.post(f"/v1/task-families/{family.id}/activate",
        headers={"Authorization": f"Bearer {token}"}, json=payload)
    assert response.status_code == 403


@pytest.mark.parametrize("change,error", [
    ({"status": "approved"}, "Only published"),
    ({"generation_diagnostics": {"generation_mode": "model"}}, "authored generation provenance"),
])
def test_activation_requires_published_authored_family(client, admin_headers, authored_activation, change, error):
    family, payload, _ = authored_activation
    case_repository.save_task_family(family.model_copy(update=change))
    before = copy.deepcopy(active_rows(family))
    response = client.post(f"/v1/task-families/{family.id}/activate", headers=admin_headers, json=payload)
    assert response.status_code == 409
    assert error in response.json()["detail"]
    assert active_rows(family) == before
    persisted = case_repository.get_task_family(family.id)
    assert persisted.version == family.version
    assert persisted.activated_at == family.activated_at




def test_activation_replaces_attempt_protocol(client, admin_headers, authored_activation):
    family, full_payload, _ = authored_activation
    single = copy.deepcopy(full_payload)
    first_attempt_only(family.id, single)
    for payload in (single, full_payload):
        activation_unit(family.id, payload)
        response = client.post(f"/v1/task-families/{family.id}/activate", headers=admin_headers, json=payload)
        assert response.status_code == 200, response.text
        current = case_repository.get_task_family(family.id)
        assert [attempt.key for attempt in current.flow_config.attempts] == list(payload["source_packs"])
        for attempt in current.flow_config.attempts:
            pack = source_pack_repository.get_pack(attempt.source_pack_id)
            assert pack.tenant_id == "tenant_a"
            assert pack.permissions["source_pack_variant"] == attempt.pack_variant
            assert [item.model_dump(mode="json") for item in pack.materials] == payload["source_packs"][attempt.key]


@pytest.mark.parametrize("owner,behavior,provide_id,error", [
    ("tenant_a", "swapped", True, None),
    ("tenant_b", "swapped", True, "activation_attempt_rubric_not_found_for_tenant:attempt_2"),
    (None, "swapped", True, "activation_attempt_rubric_not_found_for_tenant:attempt_2"),
    ("missing", "swapped", True, "activation_attempt_rubric_not_found_for_tenant:attempt_2"),
    ("tenant_a", "swapped", False, "activation_swapped_rubric_required:attempt_2"),
    ("tenant_a", "baseline", True, "activation_component_id_mismatch:attempt_2"),
])
def test_activation_resolves_attempt_rubric_for_tenant(client, admin_headers, authored_activation, owner, behavior, provide_id, error):
    from uuid import uuid4
    family, payload, _ = authored_activation
    rubric_id = uuid4()
    row = {**store.rubrics[family.rubric_id], "id": str(rubric_id), "owner_tenant_id": owner}
    row["dimensions"][0]["anchor"] = "Swapped rubric anchor."
    if owner != "missing":
        store.rubrics[rubric_id] = row
    payload["flow_config"]["attempts"][1].update(rubric_behavior=behavior,
        rubric_id=str(rubric_id) if provide_id else None)
    before = copy.deepcopy(active_rows(family))
    response = client.post(f"/v1/task-families/{family.id}/activate", headers=admin_headers, json=payload)
    if error is not None:
        assert response.status_code == 400, response.text
        assert response.json()["detail"] == error
        assert active_rows(family) == before
        persisted = case_repository.get_task_family(family.id)
        assert persisted.version == family.version
        assert persisted.activated_at == family.activated_at
        return
    assert response.status_code == 200, response.text
    assert response.json()["flow_config"]["attempts"][1]["rubric_id"] == str(rubric_id)
    from app.services.instrument_snapshot import build_instrument_snapshot
    content = case_repository.get_family_content(family.id, tenant_id="tenant_a")
    snapshot = build_instrument_snapshot(content.family, tenant_id="tenant_a", attempt_key="attempt_2", content=content)
    assert snapshot["rubric"]["id"] == str(rubric_id)
    assert snapshot["rubric"]["dimensions"][0]["anchor"] == "Swapped rubric anchor."
    assert store.rubrics[rubric_id] == row
    # Manifest sync omits generated IDs; retain the minted swapped binding.
    payload["flow_config"]["attempts"][1].pop("rubric_id")
    response = client.post(f"/v1/task-families/{family.id}/activate", headers=admin_headers, json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["flow_config"]["attempts"][1]["rubric_id"] == str(rubric_id)


def test_activation_rejects_swapped_family_rubric_without_writes(client, admin_headers, authored_activation):
    family, payload, _ = authored_activation
    payload["flow_config"]["attempts"][1].update(
        rubric_behavior="swapped", rubric_id=str(family.rubric_id))
    before = copy.deepcopy(active_rows(family))
    response = client.post(f"/v1/task-families/{family.id}/activate", headers=admin_headers, json=payload)
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "swapped_rubric_equals_family_rubric:attempt_2"
    assert active_rows(family) == before
