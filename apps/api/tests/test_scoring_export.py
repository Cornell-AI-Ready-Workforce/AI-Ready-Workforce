from uuid import UUID, uuid4

import pytest

from research_export_helpers import export_job, research_export_storage  # noqa: F401

from helpers import (
    FIXTURE_GENERATE,
    append_test_scoring_events,
    create_validated_case,
    persist_scored_result,
    steps_score,
    valid_publish_payload,
)
from app.services.object_storage import ObjectStorageWriteResult
from app.services.jobs import process_jobs_until_empty
from app.schemas.contracts import (
    AdaptiveFeedbackPair,
    AiCollaborationTimelineEntry,
    Interpretation,
    Report,
)
from app.services.exporting import build_export
from app.repositories.runtime import scoring_repository, session_repository
from app.repositories.store import store
from bound_family import publish_bound


def _key_paths(value, key, *, path="$"):
    paths = []
    if isinstance(value, dict):
        for child_key, child_value in value.items():
            child_path = f"{path}.{child_key}"
            if child_key == key:
                paths.append(child_path)
            paths.extend(_key_paths(child_value, key, path=child_path))
    elif isinstance(value, list):
        for index, child_value in enumerate(value):
            paths.extend(_key_paths(child_value, key, path=f"{path}[{index}]"))
    return paths


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _prepare_scored_session(client, admin_headers, reviewer_headers, candidate_headers):
    case_res = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Scoring Case",
            "scenario": "Investigate conversion drop",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["sql_workspace", "copilot"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace", "copilot"],
        },
    )
    case_id = case_res.json()["id"]
    gen_res = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "score-export-gen-1"},
        json=FIXTURE_GENERATE,
    )
    assert gen_res.status_code == 202
    generated = _job_result(client, gen_res.json()["job_id"], admin_headers)
    task_family_id = generated["task_family"]["id"]

    review = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "ready"},
    )
    assert review.status_code == 200
    publish = publish_bound(client, task_family_id, headers=reviewer_headers, json=valid_publish_payload())
    assert publish.status_code == 200

    session_res = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={"task_family_id": task_family_id, "candidate_id": "candidate_1", "policy": {"raw_content_opt_in": False}},
    )
    session_id = session_res.json()["id"]

    append_test_scoring_events(
        session_id,
        [
            {"event_type": "sql_query_run", "payload": {}},
            {"event_type": "sql_query_error", "payload": {}},
            {"event_type": "verification_step_completed", "payload": {}},
        ],
        producer="execution_runtime",
    )
    append_test_scoring_events(
        session_id,
        [
            {
                "event_type": "assistant_message",
                "payload": {
                    "allowed": True,
                    "message": "what should I flag?",
                    "reply": "five suggestions",
                    "suggestion_manifest": {
                        "kind": "insights",
                        "items": [
                            {"i": 1, "supported": True},
                            {
                                "i": 2,
                                "supported": False,
                                "flaw": "raw_count_trust",
                                "claim_terms": ["batch b", "defect"],
                            },
                        ],
                    },
                },
            },
        ],
        producer="assistant",
    )

    submit = client.post(f"/v1/sessions/{session_id}/submit", headers=candidate_headers, json={"final_response": "summary"})
    assert submit.status_code == 200

    # A served steps_v1 result with its scoring-time timeline.
    session = session_repository.get_session(UUID(session_id))
    score = steps_score(session.id).model_copy(update={
        "objective_metrics": {"query_error_rate": 0.5, "ai_prompt_count": 1, "policy_violation_count": 0},
        "ai_collaboration_timeline": [
            AiCollaborationTimelineEntry(kind="ai_exchange", label="Asked the AI what to flag."),
            AiCollaborationTimelineEntry(kind="claim_outcome", label="Batch B defect claim.", outcome="omitted"),
        ],
    })
    persist_scored_result(session.id, score, report=Report(
        session_id=session.id, score_result=score, interpretation=Interpretation(summary="Stored report.")))
    session_repository.save_session(session.model_copy(update={"status": "scored"}))
    return session_id


def _void_session(session_id: str) -> None:
    session = session_repository.get_session(UUID(session_id))
    assert session is not None
    session_repository.save_session(
        session.model_copy(update={"status": "void"})
    )


@pytest.mark.parametrize(
    ("metric_name", "metric_value", "error_code"),
    [
        ("query_error_rate", None, "export_metric_missing:query_error_rate"),
        ("query_error_rate", "0.2", "export_metric_invalid:query_error_rate"),
        ("ai_prompt_count", None, "export_metric_missing:ai_prompt_count"),
        ("ai_prompt_count", 1.5, "export_metric_invalid:ai_prompt_count"),
        ("policy_violation_count", None, "export_metric_missing:policy_violation_count"),
        ("policy_violation_count", False, "export_metric_invalid:policy_violation_count"),
    ],
)
def test_build_export_rejects_missing_or_wrong_typed_required_metrics(
    metric_name: str,
    metric_value: object,
    error_code: str,
) -> None:
    metrics: dict[str, object] = {
        "query_error_rate": 0.2,
        "ai_prompt_count": 1,
        "policy_violation_count": 0,
    }
    if metric_value is None:
        metrics.pop(metric_name)
    else:
        metrics[metric_name] = metric_value
    session_id = uuid4()
    score = steps_score(session_id).model_copy(update={"objective_metrics": metrics})
    report = Report(
        session_id=session_id,
        score_result=score,
        interpretation=Interpretation(summary="Test summary."),
    )

    with pytest.raises(RuntimeError, match=error_code):
        build_export(uuid4(), report)


def test_report_and_export_flow(client, admin_headers, reviewer_headers, candidate_headers, monkeypatch):
    session_id = _prepare_scored_session(client, admin_headers, reviewer_headers, candidate_headers)
    stored_report = scoring_repository.get_report(UUID(session_id))
    assert stored_report is not None
    scoring_repository.save_report(
        stored_report.model_copy(
            update={
                "score_result": stored_report.score_result.model_copy(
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

    report = client.get(f"/v1/reports/{session_id}", headers=reviewer_headers)
    assert report.status_code == 200
    report_payload = report.json()
    assert "score_result" in report_payload
    assert "objective_metrics" in report_payload["score_result"]
    assert report_payload["score_result"]["model_id"]
    assert isinstance(report_payload["score_result"]["trigger_impacts"], list)
    assert isinstance(report_payload["score_result"]["scored_at"], str)
    assert "adaptive_feedback_pair" not in report_payload["score_result"]

    # The AI-collaboration story was computed at scoring time and is served as stored.
    timeline = report_payload["score_result"]["ai_collaboration_timeline"]
    kinds = [entry["kind"] for entry in timeline]
    assert "ai_exchange" in kinds
    outcomes = [entry["outcome"] for entry in timeline if entry["kind"] == "claim_outcome"]
    assert outcomes == ["omitted"]

    storage_writes: list[dict] = []

    class FakeStorageWriter:
        def put_bytes(self, target, body: bytes, *, content_type: str):
            storage_writes.append(
                {
                    "uri": target.uri,
                    "kms_key_id": target.kms_key_id,
                    "content_type": content_type,
                    "byte_count": len(body),
                }
            )
            return ObjectStorageWriteResult(
                uri=target.uri,
                content_type=content_type,
                byte_count=len(body),
                kms_key_id=target.kms_key_id,
            )

    store.tenant_databases["tenant_a"] = {
        "tenant_id": "tenant_a",
        "connection_url": "postgresql+psycopg://owner:secret@db/tenant_a",
        "kms_key_id": "kms-export-tenant-a",
    }
    monkeypatch.setattr("app.services.exporting.get_object_storage_writer", lambda: FakeStorageWriter())

    export_submit = client.post(
        "/v1/exports",
        headers={**reviewer_headers, "Idempotency-Key": "score-export-job-1"},
        json={"session_id": session_id},
    )
    assert export_submit.status_code == 202
    export_job_id = export_submit.json()["job_id"]
    export_result = _job_result(client, export_job_id, reviewer_headers)
    export_run_id = export_result["run_id"]
    assert [item["content_type"] for item in storage_writes] == ["application/json", "text/csv"]
    assert {item["kms_key_id"] for item in storage_writes} == {"kms-export-tenant-a"}
    assert storage_writes[0]["uri"] == f"s3://aiw-operational/tenant_a/exports/{export_run_id}/bundle.json"
    assert storage_writes[1]["uri"] == f"s3://aiw-operational/tenant_a/exports/{export_run_id}/scores.csv"

    export_audit = client.get("/v1/audit-logs?action=export", headers=admin_headers)
    export_entries = [item for item in export_audit.json()["items"] if item["resource_id"] == session_id]
    assert export_entries
    assert export_entries[-1]["metadata"]["storage_persisted"] is True

    export_resp = client.get(f"/v1/exports/{export_run_id}", headers=reviewer_headers)
    assert export_resp.status_code == 200
    export_payload = export_resp.json()
    assert export_payload["schema_version"] == "2.0.0"
    assert export_payload["csv"].splitlines()[0] == ",".join(export_payload["csv_headers"])
    confidence_leaks = []
    if "confidence" in export_payload["csv_headers"]:
        confidence_leaks.append("csv_headers")
    if any(field.get("name") == "confidence" for field in export_payload["tableau_schema"]["fields"]):
        confidence_leaks.append("tableau_schema.fields")
    confidence_leaks.extend(f"json:{path}" for path in _key_paths(export_payload["json"], "confidence"))
    assert confidence_leaks == []
    assert _key_paths(export_payload, "adaptive_feedback_pair") == []


def test_void_session_export_endpoints_return_not_found(
    client,
    admin_headers,
    reviewer_headers,
    candidate_headers,
) -> None:
    session_id = _prepare_scored_session(
        client,
        admin_headers,
        reviewer_headers,
        candidate_headers,
    )
    accepted = client.post(
        "/v1/exports",
        headers={
            **reviewer_headers,
            "Idempotency-Key": "export-before-void",
        },
        json={"session_id": session_id},
    )
    assert accepted.status_code == 202
    completed = _job_result(client, accepted.json()["job_id"], reviewer_headers)

    _void_session(session_id)

    enqueue_after_void = client.post(
        "/v1/exports",
        headers={
            **reviewer_headers,
            "Idempotency-Key": "export-after-void",
        },
        json={"session_id": session_id},
    )
    assert enqueue_after_void.status_code == 404
    assert enqueue_after_void.json()["detail"] == "Session not found"

    retrieve_after_void = client.get(
        f"/v1/exports/{completed['run_id']}",
        headers=reviewer_headers,
    )
    assert retrieve_after_void.status_code == 404
    assert retrieve_after_void.json()["detail"] == "Export run not found"


def test_export_worker_fails_closed_when_session_is_voided_after_enqueue(
    client,
    admin_headers,
    reviewer_headers,
    candidate_headers,
) -> None:
    session_id = _prepare_scored_session(
        client,
        admin_headers,
        reviewer_headers,
        candidate_headers,
    )
    accepted = client.post(
        "/v1/exports",
        headers={
            **reviewer_headers,
            "Idempotency-Key": "export-void-race",
        },
        json={"session_id": session_id},
    )
    assert accepted.status_code == 202

    _void_session(session_id)
    process_jobs_until_empty()

    result = client.get(
        f"/v1/jobs/{accepted.json()['job_id']}/result",
        headers=reviewer_headers,
    )
    assert result.status_code == 200
    assert result.json()["status"] == "failed_permanent"
    assert result.json()["result"]["error_code"] == "validation_error"
    assert result.json()["result"]["error_detail"] == "session_not_exportable; error_class=ValueError"


def test_export_audit_records_storage_not_persisted_when_storage_disabled(
    client, admin_headers, reviewer_headers, candidate_headers
):
    # Object storage defaults to "disabled" in tests/dev: the export bundle is
    # still saved and retrievable via /v1/exports/{id}, but it is NOT archived to
    # object storage. Rule 6 (no silent degrade): that archival skip must be
    # explicit in the audit trail, not silently indistinguishable from a durably
    # persisted export.
    session_id = _prepare_scored_session(client, admin_headers, reviewer_headers, candidate_headers)

    export_submit = client.post(
        "/v1/exports",
        headers={**reviewer_headers, "Idempotency-Key": "export-storage-disabled-1"},
        json={"session_id": session_id},
    )
    assert export_submit.status_code == 202
    _job_result(client, export_submit.json()["job_id"], reviewer_headers)

    export_audit = client.get("/v1/audit-logs?action=export", headers=admin_headers)
    assert export_audit.status_code == 200
    entries = [item for item in export_audit.json()["items"] if item["resource_id"] == session_id]
    assert entries
    metadata = entries[-1]["metadata"]
    assert metadata["storage_persisted"] is False
    assert "storage_uris" not in metadata


@pytest.mark.usefixtures("research_export_storage")
def test_feedback_chat_research_exports_and_run_csv(client, admin_headers, monkeypatch):
    import io
    import json
    from zipfile import ZipFile
    from test_feedback_chat import chat_context, ChatProvider, reply, post_and_deliver
    from app.services import feedback_chat
    context = chat_context(client, admin_headers, monkeypatch)
    output = reply('The source says "The display can hold 12 books."')
    output.update(review_kind="source_fact", flagged_move_id="des_1", evidence_refs=[
        dict(source_id="art-library-rules", exact_span="The display can hold 12 books.", claim_field="answer")])
    monkeypatch.setattr(feedback_chat, "get_assistant_provider", lambda **kw: ChatProvider(output))
    base = f"/v1/sessions/{context['session_id']}/feedback-chat"
    assert client.get(base, headers=context["headers"]).status_code == 200
    exchange = post_and_deliver(client, context, "Please explain this choice.")
    assert exchange["reply"]["role"] == "assistant"
    assert exchange["reply"]["status"] == "delivered"
    for kind in ("raw", "derived"):
        response = export_job(client, f"/v1/assessment-runs/{context['run_id']}/research-export/{kind}", headers=admin_headers)
        assert response.status_code == 200, response.text
        with ZipFile(io.BytesIO(response.content)) as archive:
            events = [json.loads(line) for line in archive.read("records/feedback_chat_events.jsonl").splitlines()]
            assert [e["event_type"] for e in events] == ["feedback_chat_opened", "feedback_chat_message_submitted", "feedback_chat_label_flagged", "feedback_chat_reply_delivered"]
            messages = [json.loads(line) for line in archive.read("records/feedback_chat_messages.jsonl").splitlines()]
            assert {m["role"] for m in messages} == {"candidate", "assistant"}
            assert [m["text"] for m in messages] == ["Please explain this choice.", output["answer"] + "\n" + feedback_chat.FACT_FLAG_ACK]
            assert events[2]["payload"] == dict(message_id=messages[0]["id"], move_id="des_1", plan_item_id=None, review_kind="source_fact")
            assert "Please explain this choice." not in json.dumps(events)
    csv = client.get(f"/v1/assessment-runs/{context['run_id']}/export.csv", headers=admin_headers)
    assert csv.status_code == 200, csv.text
    assert "ai_feedback_chat" in csv.text
