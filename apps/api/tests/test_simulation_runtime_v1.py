from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from helpers import (
    create_validated_case,
    persist_scored_result,
    steps_score,
    valid_publish_payload,
)

from app.providers import ProviderOutput
from app.db.session import SessionLocal
from app.models.sessions import SessionModel
from app.schemas.cases import (
    CaseBlueprintSummary,
    CaseSpec,
    Rubric,
)
from app.schemas.contracts import (
    Interpretation,
    Report,
)
from app.schemas.simulation import (
    SurfaceMessageEnvelope,
    SimulationSpecV1,
    SimulationStageSpec,
    SimulationWorkspaceBinding,
)
from app.schemas.source_packs import (
    SourcePack,
    SourcePackMaterial,
)
from app.schemas.task_families import (
    TaskFamily,
    TaskFamilyFlowConfig,
)
from app.services.assistant_context import build_assistant_context_snapshot, render_assistant_context
from app.services.jobs import process_jobs_until_empty
from app.repositories.runtime import (
    case_repository,
    scoring_repository,
    session_repository,
    source_pack_repository,
)
from app.services.simulation_runtime import build_simulation_spec
from app.repositories.store import store
from bound_family import publish_bound


ASSESSMENT_TEMPLATE_ID = "tpl_assessment_core_task"


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _configure_two_attempt_flow(task_family_id: str) -> None:
    family = case_repository.get_task_family(UUID(task_family_id))
    assert family is not None
    assert len(family.variants) >= 2
    baseline_rubric = case_repository.get_rubric(family.rubric_id)
    assert baseline_rubric is not None
    attempt_2_rubric = baseline_rubric.model_copy(
        deep=True,
        update={"id": uuid4(), "version": f"{baseline_rubric.version}-attempt-2"},
    )
    case_repository.save_rubric(attempt_2_rubric, owner_tenant_id="tenant_a")

    packs = []
    for attempt_key, pack_variant in (
        ("attempt_1", "baseline"),
        ("attempt_2", "near_transfer"),
    ):
        pack = SourcePack(
            tenant_id="tenant_a",
            title=f"{attempt_key} source pack",
            materials=[
                SourcePackMaterial(
                    id=f"{attempt_key}_brief",
                    title=f"{attempt_key} brief",
                    content=f"Distinct governed material for {attempt_key}.",
                )
            ],
            permissions={"source_pack_variant": pack_variant},
            status="approved",
            approved_by="reviewer_1",
        )
        source_pack_repository.save_pack(pack)
        packs.append(pack)

    case_repository.save_task_family(
        family.model_copy(
            update={
                "flow_config": TaskFamilyFlowConfig.model_validate(
                    {
                        "attempt_mode": "two_attempt",
                        "allow_single_attempt": True,
                        "attempts": [
                            {
                                "key": "attempt_1",
                                "task_variant_id": str(family.variants[0].id),
                                "pack_variant": "baseline",
                                "source_pack_id": str(packs[0].id),
                                "rubric_behavior": "baseline",
                                "rubric_id": str(baseline_rubric.id),
                                "assessment_template_id": ASSESSMENT_TEMPLATE_ID,
                            },
                            {
                                "key": "attempt_2",
                                "task_variant_id": str(family.variants[1].id),
                                "pack_variant": "near_transfer",
                                "source_pack_id": str(packs[1].id),
                                "rubric_behavior": "swapped",
                                "rubric_id": str(attempt_2_rubric.id),
                                "assessment_template_id": ASSESSMENT_TEMPLATE_ID,
                            },
                        ],
                    }
                )
            }
        )
    )


def _create_assessment_task_family(
    client,
    admin_headers,
    reviewer_headers,
    *,
    two_attempt: bool = False,
) -> str:
    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Assessment Simulation Runtime Case",
            "scenario": "assessment core task simulation runtime test.",
            "artifacts": [
                {
                    "title": "Broken snapshot",
                    "type": "csv",
                    "source_id": "broken_snapshot",
                    "approved": True,
                }
            ],
            "metrics": [],
            "allowed_tools": ["sql_workspace", "dashboard_workspace", "copilot"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace", "dashboard_workspace", "copilot"],
        },
    )
    assert case.status_code == 201
    case_id = case.json()["id"]
    validate = client.post(f"/v1/cases/{case_id}/validate", headers=admin_headers)
    assert validate.status_code == 200
    generated = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": f"simulation-runtime-assessment-{uuid4()}"},
        json={"mode": "fixture", "template_id": ASSESSMENT_TEMPLATE_ID, "variant_count": 12},
    )
    assert generated.status_code == 202
    task_family_id = _job_result(client, generated.json()["job_id"], admin_headers)["task_family"]["id"]
    if two_attempt:
        _configure_two_attempt_flow(task_family_id)
    review = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve"},
    )
    assert review.status_code == 200
    publish = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert publish.status_code == 200
    return task_family_id


def _create_candidate_session(
    client,
    reviewer_headers,
    task_family_id: str,
    *,
    attempt_key: str | None = None,
) -> str:
    request_payload = {
        "task_family_id": task_family_id,
        "candidate_id": "candidate_1",
        "policy": {
            "raw_content_opt_in": True,
            "retention_ttl_days": 30,
            "assistant_mode": "assessment_ai_assisted",
            "demo_template_id": ASSESSMENT_TEMPLATE_ID,
        },
    }
    if attempt_key is not None:
        request_payload["attempt_key"] = attempt_key
    response = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json=request_payload,
    )
    assert response.status_code == 201
    return response.json()["id"]


def test_assessment_session_detail_exposes_simulation_spec_v1(client, admin_headers, reviewer_headers, candidate_headers):
    task_family_id = _create_assessment_task_family(client, admin_headers, reviewer_headers)
    session_id = _create_candidate_session(client, reviewer_headers, task_family_id)

    response = client.get(f"/v1/sessions/{session_id}", headers=candidate_headers)

    assert response.status_code == 200
    payload = response.json()
    spec = payload["simulation_spec"]
    assert spec["schema_version"] == "simulation_spec_v1"
    assert payload["simulation_spec_id"] == f"simulation:{task_family_id}"
    assert payload["simulation_spec_version"] == spec["version"]
    assert "simulation_spec_hash" not in payload
    assert spec["template_id"] == ASSESSMENT_TEMPLATE_ID
    assert spec["role_context"]["title"] == "Assessment Simulation Runtime Case"
    assert {stage["id"] for stage in spec["stages"]} >= {
        "stage_clarification",
        "stage_data_triage",
        "stage_exec_communication",
    }
    assert {binding["workspace_type"] for binding in spec["workspace_bindings"]} >= {"sql", "dashboard"}
    assert "executive_memo" in {item["type"] for item in spec["deliverables"]}
    data_hygiene = next(item for item in spec["rubric_evidence_map"] if item["dimension_key"] == "data_hygiene")
    assert {"sql_query_run", "verification_step_completed"}.issubset(set(data_hygiene["event_refs"]))
    assert spec["assistant_policy"]["mode"] == "assessment_ai_assisted"
    with SessionLocal() as db:
        stored = db.execute(select(SessionModel).where(SessionModel.id == session_id)).scalar_one()
    assert stored.simulation_spec_id == payload["simulation_spec_id"]
    assert stored.simulation_spec_version == payload["simulation_spec_version"]
    assert not hasattr(stored, "simulation_spec_hash")


def test_surface_message_envelope_validates_v2_contract():
    accepted = SurfaceMessageEnvelope.model_validate(
        {
            "type": "aiw.surface.event",
            "surface_id": "policy_triage",
            "stage_id": "stage_data_triage",
            "event_name": "ticket_selected",
            "payload": {"ticket_id": "T-100"},
        }
    )

    assert accepted.type == "aiw.surface.event"
    rejected = SurfaceMessageEnvelope.model_validate(
        {
            "type": "aiw.surface.validation_error",
            "surface_id": "policy_triage",
            "validation_errors": ["missing required field"],
        }
    )
    assert rejected.validation_errors == ["missing required field"]


def test_surface_message_envelope_rejects_incomplete_messages():
    try:
        SurfaceMessageEnvelope.model_validate({"type": "aiw.surface.event", "surface_id": "policy_triage"})
    except Exception as exc:
        assert "event_name" in str(exc)
    else:
        raise AssertionError("surface event without event_name should be rejected")


def test_simulation_spec_requires_approved_renderer_bindings():
    with pytest.raises(Exception) as missing_renderer:
        SimulationSpecV1(
            id="simulation:missing-renderer",
            title="Missing renderer",
            stages=[SimulationStageSpec(id="stage_1", title="Core work")],
            workspace_bindings=[SimulationWorkspaceBinding(workspace_type="sql", stage_ids=["stage_1"])],
            renderer_bindings={},
        )

    assert "renderer_binding_missing:sql" in str(missing_renderer.value)

    with pytest.raises(Exception) as unapproved_renderer:
        SimulationSpecV1(
            id="simulation:unapproved-renderer",
            title="Unapproved renderer",
            stages=[SimulationStageSpec(id="stage_1", title="Core work")],
            workspace_bindings=[SimulationWorkspaceBinding(workspace_type="sql", stage_ids=["stage_1"])],
            renderer_bindings={"sql": "native_unknown_workspace"},
        )

    assert "renderer_binding_unapproved:sql:native_unknown_workspace" in str(unapproved_renderer.value)


def test_build_simulation_spec_rejects_unknown_workspace_renderer():
    case = CaseSpec(
        tenant_id="tenant_a",
        title="Unsupported Workspace Case",
        scenario="Use a workspace that has no approved renderer.",
        blueprint_summary=CaseBlueprintSummary(workspace_modes=["quantum"]),
    )
    task_family = TaskFamily(
        case_id=case.id,
        rubric_id=uuid4(),
        rubric=Rubric(dimensions=[]),
    )

    with pytest.raises(ValueError) as exc:
        build_simulation_spec(case=case, task_family=task_family)

    assert "unsupported_workspace_renderer:quantum" in str(exc.value)


def test_task_two_assistant_context_excludes_task_one_context_for_feedback_sibling(
    client, admin_headers, reviewer_headers, candidate_headers
):
    task_family_id = _create_assessment_task_family(
        client,
        admin_headers,
        reviewer_headers,
        two_attempt=True,
    )
    prior_session_id = _create_candidate_session(client, reviewer_headers, task_family_id)
    current_session_id = _create_candidate_session(
        client,
        reviewer_headers,
        task_family_id,
        attempt_key="attempt_2",
    )

    store.session_deliverables[uuid4()] = {
        "id": str(uuid4()),
        "session_id": prior_session_id,
        "part_id": None,
        "deliverable_type": "executive_memo",
        "content_markdown": "TASK ONE DRAFT: Germany NPS rose without duplicate-response QA.",
        "content_json": {},
        "embedded_artifacts": [],
        "artifact_manifest": {},
        "status": "submitted",
    }

    score = steps_score(UUID(prior_session_id))
    persist_scored_result(
        UUID(prior_session_id),
        score,
        report=Report(
            session_id=UUID(prior_session_id),
            score_result=score,
            interpretation=Interpretation(
                summary="TASK ONE FEEDBACK: tighten data QA and comment triangulation.",
                suggestions=[],
            ),
        ),
    )

    prior = session_repository.get_session(UUID(prior_session_id))
    assert prior is not None
    session_repository.save_session(
        prior.model_copy(
            update={
                "policy": {
                    **prior.policy,
                    "feedback_condition": "ai_feedback",
                }
            }
        )
    )
    current = session_repository.get_session(UUID(current_session_id))
    assert current is not None
    session_repository.save_session(
        current.model_copy(
            update={
                "policy": {
                    **current.policy,
                    "source_session_id": prior_session_id,
                    "source_pack_variant": "attempt_2_sibling",
                    "feedback_condition": "ai_feedback",
                }
            }
        )
    )

    snapshot = build_assistant_context_snapshot(UUID(current_session_id), tenant_id="tenant_a")
    rendered = render_assistant_context(snapshot)
    snapshot_payload = snapshot.model_dump(mode="json")

    assert not any(key.startswith("prior_") for key in snapshot_payload)
    assert not any(key.startswith("prior_") for key in snapshot.context_keys)
    for task_one_text in (
        "TASK ONE DRAFT",
        "TASK ONE FEEDBACK",
        "Data QA Reproducibility",
        "Comment Theme Analysis",
        "Prior attempt",
        "prior_",
    ):
        assert task_one_text not in rendered
        assert task_one_text not in str(snapshot_payload)


def test_assistant_endpoint_uses_request_stage_override(
    client, admin_headers, reviewer_headers, candidate_headers, monkeypatch
):
    captured_prompt: dict[str, str] = {}

    class CapturingAssistantProvider:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            captured_prompt["prompt"] = prompt
            return ProviderOutput(
                content="Stage-aware hint.",
                model="fake",
                provider="fake",
                latency_ms=1,
            )

    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: CapturingAssistantProvider())
    task_family_id = _create_assessment_task_family(client, admin_headers, reviewer_headers)
    session_id = _create_candidate_session(client, reviewer_headers, task_family_id)

    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={
            "message": "What should I verify next?",
            "stage_id": "stage_initial_plan",
            "stage_title": "Initial plan",
        },
    )

    assert response.status_code == 200
    assert response.json()["response"] == "Stage-aware hint."
    assert "- current_stage_id: stage_initial_plan" in captured_prompt["prompt"]
    assert "- current_stage_title: Initial plan" in captured_prompt["prompt"]

    events = client.get(f"/v1/sessions/{session_id}/events", headers=admin_headers)
    assert events.status_code == 200
    assistant_events = [item for item in events.json()["items"] if item["event_type"] == "assistant_message"]
    assert assistant_events
    assert assistant_events[-1]["payload"]["current_stage_id"] == "stage_initial_plan"


def test_assistant_endpoint_excludes_prior_attempt_context_for_feedback_sibling(
    client, admin_headers, reviewer_headers, candidate_headers, monkeypatch
):
    captured_prompt: dict[str, str] = {}

    class CapturingAssistantProvider:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            captured_prompt["prompt"] = prompt
            return ProviderOutput(
                content="Review the current task evidence.",
                model="fake",
                provider="fake",
                latency_ms=1,
            )

    monkeypatch.setattr(
        "app.services.assistant.get_assistant_provider",
        lambda **_kwargs: CapturingAssistantProvider(),
    )
    task_family_id = _create_assessment_task_family(
        client,
        admin_headers,
        reviewer_headers,
        two_attempt=True,
    )
    prior_session_id = _create_candidate_session(
        client, reviewer_headers, task_family_id
    )
    current_session_id = _create_candidate_session(
        client,
        reviewer_headers,
        task_family_id,
        attempt_key="attempt_2",
    )
    task_one_draft = "TASK ONE ENDPOINT DRAFT: Germany NPS rose without duplicate-response QA."
    task_one_summary = "TASK ONE ENDPOINT FEEDBACK: tighten data QA on duplicate rows."
    store.session_deliverables[uuid4()] = {
        "id": str(uuid4()),
        "session_id": prior_session_id,
        "part_id": None,
        "deliverable_type": "executive_memo",
        "content_markdown": task_one_draft,
        "content_json": {},
        "embedded_artifacts": [],
        "artifact_manifest": {},
        "status": "submitted",
    }
    score = steps_score(UUID(prior_session_id))
    persist_scored_result(
        UUID(prior_session_id),
        score,
        report=Report(
            session_id=UUID(prior_session_id),
            score_result=score,
            interpretation=Interpretation(summary=task_one_summary, suggestions=[]),
        ),
    )
    persisted_report = scoring_repository.get_report(UUID(prior_session_id))
    assert persisted_report is not None
    assert persisted_report.interpretation.summary == task_one_summary

    prior = session_repository.get_session(UUID(prior_session_id))
    assert prior is not None
    session_repository.save_session(
        prior.model_copy(
            update={
                "policy": {
                    **prior.policy,
                    "feedback_condition": "ai_feedback",
                }
            }
        )
    )
    current = session_repository.get_session(UUID(current_session_id))
    assert current is not None
    session_repository.save_session(
        current.model_copy(
            update={
                "policy": {
                    **current.policy,
                    "source_session_id": prior_session_id,
                    "source_pack_variant": "attempt_2_sibling",
                    "feedback_condition": "ai_feedback",
                }
            }
        )
    )

    response = client.post(
        f"/v1/sessions/{current_session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "How do I strengthen this task?"},
    )

    assert response.status_code == 200
    prompt = captured_prompt["prompt"]
    assert task_one_draft not in prompt
    assert task_one_summary not in prompt
    assert "Prior attempt" not in prompt


def test_assistant_endpoint_rejects_invalid_request_stage(
    client, admin_headers, reviewer_headers, candidate_headers
):
    task_family_id = _create_assessment_task_family(client, admin_headers, reviewer_headers)
    session_id = _create_candidate_session(client, reviewer_headers, task_family_id)

    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "What should I verify next?", "stage_id": "not_a_stage"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid assistant stage_id for this session: not_a_stage"
