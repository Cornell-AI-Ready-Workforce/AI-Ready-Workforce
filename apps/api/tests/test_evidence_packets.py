import copy
import pytest
from uuid import UUID, uuid4

from app.schemas.contracts import AdaptiveFeedbackPair
from app.services.jobs import process_jobs_until_empty
from app.repositories.runtime import (
    case_repository,
    scoring_repository,
    session_repository,
    source_pack_repository,
)
from helpers import FIXTURE_GENERATE, create_validated_case, valid_publish_payload
from bound_family import publish_bound
from stored_steps import store_steps_score


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _source_pack_payload() -> dict:
    return {
        "title": "Facilitator feedback source pack",
        "description": "Approved source material for written-feedback review.",
        "source_type": "facilitator_feedback",
        "materials": [
            {
                "id": "feedback-001",
                "title": "Feedback quality sample",
                "content": "Use specific learner evidence, clear next steps, and a constructive tone.",
                "metadata": {"program": "tenant_training_program"},
            }
        ],
        "permissions": {
            "allowed_for_generation": True,
            "approved_by": "program_owner",
            "source_pack_owner": "program_owner",
            "source_pack_version": "facilitator-feedback-v1",
            "allowed_ai_policy": "Built-in assessment assistant only.",
            "prohibited_assumptions": ["Do not invent learner context."],
            "known_failure_cases": ["Vague encouragement without learner evidence."],
        },
        "retention_ttl_days": 30,
        "reviewer_note_visibility": "staff_only",
    }


def test_evidence_packet_materializes_full_governed_trace(client, admin_headers, reviewer_headers, candidate_headers):
    pack = client.post("/v1/source-packs", headers=admin_headers, json=_source_pack_payload())
    assert pack.status_code == 201
    pack_id = pack.json()["id"]
    approved = client.post(f"/v1/source-packs/{pack_id}/approve", headers=admin_headers, json={"review_note": "approved"})
    assert approved.status_code == 200

    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Facilitator Feedback Evidence Case",
            "scenario": "Rewrite facilitator feedback with evidence-specific guidance.",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["copilot"],
            "assessment_format": "facilitator_feedback",
            "source_pack_id": pack_id,
            "simulator_block_ids": ["written_feedback_review"],
            "simulator_tool_ids": ["copilot"],
        },
    )
    assert case.status_code == 201
    case_id = case.json()["id"]
    validated = client.post(f"/v1/cases/{case_id}/validate", headers=admin_headers)
    assert validated.status_code == 200

    generated = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "evidence-packet-generate-1"},
        json=FIXTURE_GENERATE,
    )
    assert generated.status_code == 202
    generated_result = _job_result(client, generated.json()["job_id"], admin_headers)
    task_family_id = generated_result["task_family"]["id"]

    review = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "ready for evidence packet test"},
    )
    assert review.status_code == 200
    publish = publish_bound(client, task_family_id, headers=reviewer_headers, json=valid_publish_payload())
    assert publish.status_code == 200

    session = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={"task_family_id": task_family_id, "candidate_id": "candidate_1", "policy": {"raw_content_opt_in": True, "retention_ttl_days": 30}},
    )
    assert session.status_code == 201
    session_id = session.json()["id"]

    submit = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "The rewrite cites learner evidence and gives a clear next step."},
    )
    assert submit.status_code == 200
    store_steps_score(session_id)
    scored_report = scoring_repository.get_report(UUID(session_id))
    assert scored_report is not None
    scoring_repository.save_report(
        scored_report.model_copy(
            update={
                "score_result": scored_report.score_result.model_copy(
                    update={
                        "adaptive_feedback_pair": AdaptiveFeedbackPair(
                            pre_feedback=0.4,
                            post_feedback=0.8,
                        )
                    }
                )
            }
        )
    )

    submitted_review = client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=reviewer_headers,
        json={
            "dimension_scores": [
                {"name": "Feedback specificity", "weight": 60, "score": 4},
                {"name": "Constructive next steps", "weight": 40, "score": 5},
            ],
            "decision": "approved",
            "reviewer_note": "Evidence packet should include this adjudication.",
        },
    )
    assert submitted_review.status_code == 201

    stored_session = session_repository.get_session(UUID(session_id))
    assert stored_session is not None
    frozen = stored_session.instrument_snapshot
    current_family = case_repository.get_task_family(stored_session.task_family_id)
    assert current_family is not None
    current_case = case_repository.get_case(current_family.case_id)
    assert current_case is not None
    current_rubric = case_repository.get_rubric(current_family.rubric_id)
    assert current_rubric is not None
    current_pack = source_pack_repository.get_pack(UUID(pack_id))
    assert current_pack is not None

    case_repository.save_case(
        current_case.model_copy(update={"title": "Edited current-row case"})
    )
    case_repository.save_rubric(
        current_rubric.model_copy(
            update={
                "dimensions": [
                    current_rubric.dimensions[0].model_copy(
                        update={"anchor": "Edited current-row rubric anchor"}
                    ),
                    *current_rubric.dimensions[1:],
                ]
            }
        ), owner_tenant_id=current_case.tenant_id
    )
    source_pack_repository.save_pack(
        current_pack.model_copy(
            update={
                "materials": [
                    current_pack.materials[0].model_copy(
                        update={"content": "Edited current-row source material."}
                    ),
                    *current_pack.materials[1:],
                ]
            }
        )
    )
    case_repository.save_task_family(
        current_family.model_copy(
            update={
                "generation_diagnostics": {
                    **current_family.generation_diagnostics,
                    "generation_job_id": str(uuid4()),
                }
            }
        )
    )

    packet_job = client.post(
        "/v1/evidence-packets",
        headers={**reviewer_headers, "Idempotency-Key": "evidence-packet-export-1"},
        json={"session_id": session_id},
    )
    assert packet_job.status_code == 202
    packet_result = _job_result(client, packet_job.json()["job_id"], reviewer_headers)
    packet_id = packet_result["packet_id"]

    packet_response = client.get(f"/v1/evidence-packets/{packet_id}", headers=reviewer_headers)
    assert packet_response.status_code == 200
    packet = packet_response.json()
    continuity = packet["continuity_ids"]
    assert continuity["source_pack_id"] == pack_id
    assert continuity["generation_job_id"] == generated.json()["job_id"]
    assert continuity["case_id"] == case_id
    assert continuity["task_family_id"] == task_family_id
    assert continuity["session_id"] == session_id
    assert continuity["score_result_id"]
    assert continuity["review_id"] == submitted_review.json()["id"]
    assert continuity["calibration_snapshot_id"] == "default"
    assert continuity["export_id"] == packet_id
    assert packet["governance"]["source_pack_status"] == "approved"
    assert packet["governance"]["source_pack_owner"] == "program_owner"
    assert packet["governance"]["source_pack_version"] == "facilitator-feedback-v1"
    assert packet["governance"]["source_policy_status"] == "approved"
    assert packet["governance"]["allowed_ai_policy"] == "Built-in assessment assistant only."
    assert packet["governance"]["prohibited_assumptions"] == ["Do not invent learner context."]
    assert packet["governance"]["known_failure_cases"] == ["Vague encouragement without learner evidence."]
    assert packet["review"]["reviewer_note"] == "Evidence packet should include this adjudication."
    assert "adaptive_feedback_pair" not in packet["score"]
    assert packet["case_spec"]["title"] == frozen["case"]["title"]
    assert (
        packet["rubric"]["dimensions"][0]["anchor"]
        == frozen["rubric"]["dimensions"][0]["anchor"]
    )
    assert (
        packet["source_pack"]["materials"][0]["content"]
        == frozen["pack"]["materials"][0]["content"]
    )


def _scored_reviewed_session(client, admin_headers, reviewer_headers, candidate_headers, *, idem) -> str:
    """Build a scored + reviewed facilitator-feedback session ready to export.

    Extracted from ``test_evidence_packet_materializes_full_governed_trace`` so
    the WS10 A5 export test can issue two packets against the SAME session.
    """
    pack = client.post("/v1/source-packs", headers=admin_headers, json=_source_pack_payload())
    assert pack.status_code == 201
    pack_id = pack.json()["id"]
    assert client.post(
        f"/v1/source-packs/{pack_id}/approve", headers=admin_headers, json={"review_note": "approved"}
    ).status_code == 200

    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Facilitator Feedback Evidence Case",
            "scenario": "Rewrite facilitator feedback with evidence-specific guidance.",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["copilot"],
            "assessment_format": "facilitator_feedback",
            "source_pack_id": pack_id,
            "simulator_block_ids": ["written_feedback_review"],
            "simulator_tool_ids": ["copilot"],
        },
    )
    assert case.status_code == 201
    case_id = case.json()["id"]
    assert client.post(f"/v1/cases/{case_id}/validate", headers=admin_headers).status_code == 200

    generated = client.post(
        f"/v1/cases/{case_id}/generate", headers={**admin_headers, "Idempotency-Key": f"{idem}-generate"},
                                         json=FIXTURE_GENERATE
    )
    assert generated.status_code == 202
    task_family_id = _job_result(client, generated.json()["job_id"], admin_headers)["task_family"]["id"]
    assert client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "ready"},
    ).status_code == 200
    assert publish_bound(
        client, task_family_id, headers=reviewer_headers, json=valid_publish_payload()
    ).status_code == 200

    session = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={
            "task_family_id": task_family_id,
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": True, "retention_ttl_days": 30},
        },
    )
    assert session.status_code == 201
    session_id = session.json()["id"]
    assert client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "The rewrite cites learner evidence and gives a clear next step."},
    ).status_code == 200
    store_steps_score(session_id)
    assert client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=reviewer_headers,
        json={
            "dimension_scores": [
                {"name": "Feedback specificity", "weight": 60, "score": 4},
                {"name": "Constructive next steps", "weight": 40, "score": 5},
            ],
            "decision": "approved",
            "reviewer_note": "Evidence packet should include this adjudication.",
        },
    ).status_code == 201
    return session_id


def _export_packet(client, reviewer_headers, session_id, *, idem) -> dict:
    packet_job = client.post(
        "/v1/evidence-packets",
        headers={**reviewer_headers, "Idempotency-Key": idem},
        json={"session_id": session_id},
    )
    assert packet_job.status_code == 202
    packet_id = _job_result(client, packet_job.json()["job_id"], reviewer_headers)["packet_id"]
    packet = client.get(f"/v1/evidence-packets/{packet_id}", headers=reviewer_headers)
    assert packet.status_code == 200
    return packet.json()


def test_evidence_packet_export_embeds_event_slice_and_prior_export_is_immutable(
    client, admin_headers, reviewer_headers, candidate_headers
):
    """WS10 A5: an evidence packet is an immutable export that snapshots the
    evidence view at export time — a re-export issues a NEW packet id, the prior
    export's stored bytes are untouched, and each packet embeds the event-slice
    reference it currently lacks ({store, session_id, stream_position,
    event_count})."""
    from uuid import UUID

    from app.repositories.store import store

    session_id = _scored_reviewed_session(
        client, admin_headers, reviewer_headers, candidate_headers, idem="evidence-slice-1"
    )

    first = _export_packet(client, reviewer_headers, session_id, idem="evidence-slice-export-1")
    first_id = first["packet_id"]
    stored_before = copy.deepcopy(store.evidence_packets[UUID(first_id)])

    # A re-export is a NEW export (new packet id) — a packet is never rebuilt.
    second = _export_packet(client, reviewer_headers, session_id, idem="evidence-slice-export-2")
    assert second["packet_id"] != first_id

    # Prior export is immutable — its stored bytes are byte-identical afterwards.
    assert store.evidence_packets[UUID(first_id)] == stored_before

    # Both exports embed the event-slice reference (the field the packet lacks today).
    for packet in (first, second):
        slice_ref = packet.get("evidence_slice")
        assert slice_ref, "evidence packet is missing its event-slice reference"
        assert slice_ref["store"] == "event_logs"
        assert str(slice_ref["session_id"]) == str(session_id)
        assert "stream_hash" not in slice_ref
        assert slice_ref["event_count"] >= 1
        assert "stream_position" in slice_ref


def test_evidence_packet_blocks_until_review_and_calibration_exist(client, admin_headers, reviewer_headers, candidate_headers):
    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Ungoverned Evidence Case",
            "scenario": "Analyze a response.",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["copilot"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["copilot"],
        },
    )
    assert case.status_code == 201
    case_id = case.json()["id"]
    generated = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "evidence-packet-block-generate-1"},
        json=FIXTURE_GENERATE,
    )
    assert generated.status_code == 202
    task_family_id = _job_result(client, generated.json()["job_id"], admin_headers)["task_family"]["id"]
    review = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "ready"},
    )
    assert review.status_code == 200
    publish = publish_bound(client, task_family_id, headers=reviewer_headers, json=valid_publish_payload())
    assert publish.status_code == 200
    session = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={"task_family_id": task_family_id, "candidate_id": "candidate_1", "policy": {"raw_content_opt_in": True}},
    )
    assert session.status_code == 201
    session_id = session.json()["id"]
    submit = client.post(f"/v1/sessions/{session_id}/submit", headers=candidate_headers, json={"final_response": "response"})
    assert submit.status_code == 200
    store_steps_score(session_id)

    packet_job = client.post(
        "/v1/evidence-packets",
        headers={**reviewer_headers, "Idempotency-Key": "evidence-packet-block-export-1"},
        json={"session_id": session_id},
    )
    assert packet_job.status_code == 202
    process_jobs_until_empty()
    result = client.get(f"/v1/jobs/{packet_job.json()['job_id']}/result", headers=reviewer_headers)
    assert result.status_code == 200
    payload = result.json()
    assert payload["status"] == "failed_permanent"
    assert payload["result"]["error_code"] == "validation_error"
    assert payload["result"]["error_detail"] == "error_class=ValueError"


def _stored_nonzero(packet: dict) -> None:
    """A stored packet whose score holds a non-zero confidence at the top and per dimension."""
    from app.repositories.store import store

    stored = copy.deepcopy(store.evidence_packets[UUID(packet["packet_id"])])
    score = stored["packet"]["score"]
    score["confidence"] = 0.82
    score["dimension_evidence"]["delegation"] = {"score": 0.8, "confidence": 0.6, "levelCertainty": 2}
    store.evidence_packets[UUID(packet["packet_id"])] = stored


@pytest.mark.parametrize("stored", [None, _stored_nonzero], ids=["built", "stored_nonzero"])
def test_evidence_packet_serves_no_model_confidence(stored, client, admin_headers, reviewer_headers, candidate_headers):
    from confidence_scan import confidence_leaks, stored_confidences

    session_id = _scored_reviewed_session(client, admin_headers, reviewer_headers, candidate_headers, idem="conf")
    packet = _export_packet(client, reviewer_headers, session_id, idem="conf-export")
    if stored is not None:
        stored(packet)
        packet = client.get(f"/v1/evidence-packets/{packet['packet_id']}", headers=reviewer_headers).json()
    assert stored_confidences(session_id) == [0.0]
    assert packet["score"]["overall_score"] is not None and packet["score"]["dimension_scores"]
    assert confidence_leaks(packet) == []
