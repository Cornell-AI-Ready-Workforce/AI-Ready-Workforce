from datetime import datetime, timezone
import hashlib
import json
from uuid import UUID, uuid4

from sqlalchemy import delete

from tests_tenancy_postgres.staff_identity import provisioned_access_token
from app.models.entities import ReviewQueueModel
from app.schemas.contracts import ReviewQueueItem
from app.services.jobs import process_jobs_until_empty
from app.services.org_directory import ensure_organization
from app.repositories.runtime import (
    case_repository,
    scoring_repository,
    session_repository,
)
from app.repositories.store import store
from helpers import (
    FIXTURE_GENERATE,
    STEPS_LEVELS,
    append_test_scoring_events,
    create_validated_case,
    valid_publish_payload,
)
from bound_family import publish_bound
from stored_steps import store_steps_score


def _assert_no_kappa(payload: object) -> None:
    if isinstance(payload, dict):
        assert all("kappa" not in str(key).lower() for key in payload)
        for value in payload.values():
            _assert_no_kappa(value)
    elif isinstance(payload, list):
        for value in payload:
            _assert_no_kappa(value)
    elif isinstance(payload, str):
        assert "kappa" not in payload.lower()
        assert "κ" not in payload


def _job_result(client, job_id: str, headers: dict[str, str]) -> dict:
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _candidate_headers(candidate_id: str, tenant_id: str = "tenant_a") -> dict[str, str]:
    token = provisioned_access_token(role="candidate", user_id=candidate_id, tenant_id=tenant_id).access_token
    return {"Authorization": f"Bearer {token}"}


def _create_scored_review_session(client, admin_headers, reviewer_headers) -> str:
    case_response = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Live reviewer workflow case",
            "scenario": "Assess pricing reasoning and evidence quality.",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["sql_workspace", "copilot"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace", "copilot"],
        },
    )
    assert case_response.status_code == 201
    case_id = case_response.json()["id"]

    validated = client.post(f"/v1/cases/{case_id}/validate", headers=admin_headers)
    assert validated.status_code == 200

    generated = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "submission-review-generate-1"},
        json=FIXTURE_GENERATE,
    )
    assert generated.status_code == 202
    task_family_id = _job_result(client, generated.json()["job_id"], admin_headers)["task_family"]["id"]

    review = client.post(
        f"/v1/task-families/{task_family_id}/review",
        headers=reviewer_headers,
        json={"decision": "approve", "review_note": "ready for reviewer workflow test"},
    )
    assert review.status_code == 200

    publish = publish_bound(
        client, task_family_id,
        headers=reviewer_headers,
        json=valid_publish_payload(),
    )
    assert publish.status_code == 200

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

    candidate = _candidate_headers("candidate_1")
    append_test_scoring_events(
        session_id,
        [
            {
                "event_type": "session_started",
                "payload": {"source": "preflight_accepted"},
            }
        ],
        producer="session_lifecycle",
    )
    append_test_scoring_events(
        session_id,
        [
            {
                "event_type": "assistant_message",
                "payload": {
                    "allowed": True,
                    "message": "Help me review this result.",
                    "reply": "Check the source evidence.",
                },
            }
        ],
        producer="assistant",
    )
    append_test_scoring_events(
        session_id,
        [
            {
                "event_type": "verification_step_completed",
                "payload": {"kind": "query_check"},
            },
            {"event_type": "sql_query_error", "payload": {}},
        ],
        producer="execution_runtime",
    )

    submit = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate,
        json={
            "final_response": (
                "Recommendation: choose the lower price increase. "
                "Evidence: churn risk rises sharply in the case data."
            )
        },
    )
    assert submit.status_code == 200

    # The stored result carries a review item, so the session reaches the reviewer console.
    store_steps_score(session_id)
    return session_id


def _mark_session_as_assessment_participant(session_id: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    run_id = uuid4()
    participant_id = uuid4()
    session = session_repository.get_session(UUID(session_id))
    assert session is not None
    store.assessment_runs[run_id] = {
        "id": str(run_id),
        "organization_id": "tenant_a",
        "task_family_id": str(session.task_family_id),
        "attempt_keys": ["attempt_1"],
        "policy": {"oral_defense_required": False},
        "title": "assessment calibration follow-up sample",
        "status": "active",
        "created_by": "test",
        "created_at": now,
        "updated_at": now,
    }
    store.assessment_participants[participant_id] = {
        "id": str(participant_id),
        "organization_id": "tenant_a",
        "run_id": str(run_id),
        "task_family_id": str(session.task_family_id),
        "is_preview": False,
        "session_id": session_id,
        "participant_label": "Assessment Calibration Candidate",
        "participant_email": "assessment-calibration@example.test",
        "launch_token_hash": f"hash_{participant_id}",
        "launch_metadata": {},
        "created_at": now,
        "updated_at": now,
    }


def _remove_review_queue_item(session_id: str) -> None:
    with store.review_queue._session_factory() as db:
        db.execute(delete(ReviewQueueModel).where(ReviewQueueModel.session_id == session_id))
        db.commit()


def _void_session(session_id: str) -> None:
    session = session_repository.get_session(UUID(session_id))
    assert session is not None
    session_repository.save_session(
        session.model_copy(update={"status": "void"})
    )


def test_submission_review_snapshot_and_review_persistence(client, admin_headers, reviewer_headers):
    session_id = _create_scored_review_session(client, admin_headers, reviewer_headers)

    snapshot = client.get(f"/v1/submissions/{session_id}", headers=reviewer_headers)
    assert snapshot.status_code == 200
    payload = snapshot.json()
    assert payload["item"]["session_id"] == session_id
    assert payload["item"]["status"] in {"open", "in_review"}
    assert payload["queue_position"] == 1
    assert payload["queue_total"] == 1
    assert payload["memo"]["word_count"] > 5
    assert payload["memo"]["citation_count"] is None
    assert payload["memo"]["sections"][0]["heading"] == "Submission"
    assert payload["rubric"]
    assert payload["rubric"][0]["score_bands"] == {
        "1": "The whole job is pushed to the assistant, or AI is avoided with no deliberate split",
        "3": "Handoffs are reasonable but unscoped in places",
        "5": "Deliberate split: bounded handoffs, human-owned reading and conclusions",
    }
    assert payload["cohort_median"] is None
    assert payload["ai_score"] is not None
    assert payload["telemetry"]
    assert payload["anchors"] == []

    review = client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=reviewer_headers,
        json={
            "dimension_scores": [
                {"name": "Structured reasoning", "weight": 30, "score": 4},
                {"name": "Data interpretation", "weight": 25, "score": 3},
                {"name": "Commercial judgment", "weight": 25, "score": 4},
                {"name": "Communication", "weight": 20, "score": 5},
            ],
            "decision": "approved",
            "reviewer_note": "Reviewer confirmed the score with evidence-linked rationale.",
        },
    )
    assert review.status_code == 201
    review_payload = review.json()
    assert review_payload["session_id"] == session_id
    assert review_payload["reviewer_id"] == "hiring_specialist_1"
    assert review_payload["composite_score"] == 4.0

    duplicate = client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=reviewer_headers,
        json={
            "dimension_scores": [{"name": "Structured reasoning", "weight": 100, "score": 4}],
            "decision": "approved",
        },
    )
    assert duplicate.status_code == 409
    assert "already has a submitted review from this reviewer" in duplicate.json()["detail"]

    human_review = client.get(f"/v1/reports/{session_id}/human-review", headers=reviewer_headers)
    assert human_review.status_code == 200
    assert human_review.json()["notes_markdown"] == "Reviewer confirmed the score with evidence-linked rationale."
    assert human_review.json()["dimension_overrides"]["Structured reasoning"] == 0.8


def test_blind_calibration_snapshot_starts_unrated_and_hides_assisted_context(
    client,
    admin_headers,
    reviewer_headers,
):
    session_id = _create_scored_review_session(client, admin_headers, reviewer_headers)
    session = session_repository.get_session(UUID(session_id))
    assert session is not None and session.final_response is not None
    selected_text = "Recommendation"
    start_offset = session.final_response.index(selected_text)
    highlight = client.post(
        f"/v1/submissions/{session_id}/evidence-highlights",
        headers=reviewer_headers,
        json={
            "tone": "quote",
            "start_offset": start_offset,
            "end_offset": start_offset + len(selected_text),
        },
    )
    assert highlight.status_code == 201

    snapshot = client.get(
        f"/v1/submissions/{session_id}?review_mode=blind_calibration",
        headers=reviewer_headers,
    )

    assert snapshot.status_code == 200, snapshot.text
    payload = snapshot.json()
    assert payload["review_mode"] == "blind_calibration"
    assert payload["item"]["candidate_label"] != "Assessment Calibration Candidate"
    assert payload["item"]["candidate_email"] is None
    assert payload["item"]["score_out_of_5"] is None
    assert payload["item"]["reason"] == "Blind calibration"
    assert payload["item"]["reviewer_count"] is None
    assert payload["item"]["required_reviewer_count"] is None
    assert payload["queue_position"] == 1
    assert payload["queue_total"] == 1
    assert payload["prev_session_id"] is None
    assert payload["next_session_id"] is None
    assert payload["cohort_median"] is None
    assert payload["ai_score"] is None
    assert payload["telemetry"] == []
    assert payload["rater_scores"] == []
    assert all(
        isinstance(span, str)
        for section in payload["memo"]["sections"]
        for span in section["spans"]
    )
    assert all(row["score"] is None for row in payload["rubric"])
    receipt = payload["blindness_receipt"]
    assert receipt["policy_version"] == "1.0"
    assert receipt["instrument_hash"]
    assert receipt["rubric_version"]
    assert receipt["candidate_identity_hidden"] is True
    assert receipt["model_score_hidden"] is True
    assert receipt["cohort_context_hidden"] is True
    assert receipt["other_raters_hidden"] is True
    assert receipt["telemetry_hidden"] is True
    assert receipt["rubric_started_unrated"] is True

    missing_receipt = client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=reviewer_headers,
        json={
            "review_mode": "blind_calibration",
            "dimension_scores": [
                {"name": "Structured reasoning", "weight": 100, "score": 4},
            ],
            "reviewer_note": "Blind rating grounded in the submitted work.",
        },
    )
    assert missing_receipt.status_code == 422

    review = client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=reviewer_headers,
        json={
            "review_mode": "blind_calibration",
            "blindness_receipt_id": receipt["receipt_id"],
            "dimension_scores": [
                {**row, "score": 4}
                for row in payload["rubric"]
            ],
            "reviewer_note": "Blind rating grounded in the submitted work.",
        },
    )
    assert review.status_code == 201, review.text
    review_payload = review.json()
    assert review_payload["review_mode"] == "blind_calibration"
    assert review_payload["decision"] is None
    assert review_payload["blindness_receipt"]["receipt_id"] == receipt["receipt_id"]
    assert store.human_reviews.get(UUID(session_id)) is None


def test_assisted_adjudication_requires_two_blind_ratings_and_records_lineage(
    client,
    admin_headers,
    reviewer_headers,
):
    session_id = _create_scored_review_session(client, admin_headers, reviewer_headers)
    reviewer_two_token = provisioned_access_token(
        role="hiring_specialist",
        user_id="hiring_specialist_2",
        tenant_id="tenant_a",
    ).access_token
    reviewer_two_headers = {"Authorization": f"Bearer {reviewer_two_token}"}

    premature = client.get(
        f"/v1/submissions/{session_id}?review_mode=assisted_adjudication",
        headers=reviewer_headers,
    )
    assert premature.status_code == 409

    for headers, score in ((reviewer_headers, 4), (reviewer_two_headers, 2)):
        blind_snapshot = client.get(
            f"/v1/submissions/{session_id}?review_mode=blind_calibration",
            headers=headers,
        )
        assert blind_snapshot.status_code == 200, blind_snapshot.text
        blind_payload = blind_snapshot.json()
        receipt_id = blind_payload["blindness_receipt"]["receipt_id"]
        response = client.post(
            f"/v1/submissions/{session_id}/reviews",
            headers=headers,
            json={
                "review_mode": "blind_calibration",
                "blindness_receipt_id": receipt_id,
                "dimension_scores": [
                    {**row, "score": score}
                    for row in blind_payload["rubric"]
                ],
                "reviewer_note": f"Independent blind rating at band {score}.",
            },
        )
        assert response.status_code == 201, response.text

    assert store.human_reviews.get(UUID(session_id)) is None

    snapshot = client.get(
        f"/v1/submissions/{session_id}?review_mode=assisted_adjudication",
        headers=admin_headers,
    )
    assert snapshot.status_code == 200, snapshot.text
    payload = snapshot.json()
    assert payload["review_mode"] == "assisted_adjudication"
    assert payload["blindness_receipt"] is None
    assert payload["ai_score"] is not None
    assert [row["score"] for row in payload["rater_scores"]] == [4.0, 2.0]
    assert payload["rubric"][0]["score"] == 3.0
    adjudicated_scores = [
        {**row, "score": 3}
        for row in payload["rubric"]
    ]

    ensure_organization("tenant_b")
    other_tenant_token = provisioned_access_token(
        role="admin",
        user_id="tenant_b_admin",
        tenant_id="tenant_b",
    ).access_token
    other_tenant_headers = {"Authorization": f"Bearer {other_tenant_token}"}
    cross_tenant_snapshot = client.get(
        f"/v1/submissions/{session_id}?review_mode=assisted_adjudication",
        headers=other_tenant_headers,
    )
    assert cross_tenant_snapshot.status_code == 404
    cross_tenant_adjudication = client.post(
        f"/v1/submissions/{session_id}/adjudications",
        headers=other_tenant_headers,
        json={
            "classification": "no_material_disagreement",
            "dimension_scores": adjudicated_scores,
            "adjudicator_note": "Cross-tenant adjudication must not resolve the session.",
        },
    )
    assert cross_tenant_adjudication.status_code == 404

    adjudication = client.post(
        f"/v1/submissions/{session_id}/adjudications",
        headers=admin_headers,
        json={
            "classification": "rater_interpretation",
            "dimension_scores": adjudicated_scores,
            "adjudicator_note": "The raters used different thresholds; band 3 best matches the frozen anchor.",
        },
    )
    assert adjudication.status_code == 201, adjudication.text
    adjudication_payload = adjudication.json()
    assert adjudication_payload["blind_review_ids"] == sorted(adjudication_payload["blind_review_ids"])
    assert len(adjudication_payload["blind_review_ids"]) == 2
    assert adjudication_payload["instrument_hash"]
    assert adjudication_payload["rubric_version"]
    assert adjudication_payload["model_id"]

    duplicate = client.post(
        f"/v1/submissions/{session_id}/adjudications",
        headers=admin_headers,
        json={
            "classification": "no_material_disagreement",
            "dimension_scores": adjudicated_scores,
            "adjudicator_note": "Duplicate adjudication must not overwrite the immutable receipt.",
        },
    )
    assert duplicate.status_code == 409


def test_missing_model_score_stays_unavailable() -> None:
    from app.services.submission_reviews import _score_to_five_point

    assert _score_to_five_point(None) is None
    assert _score_to_five_point(0) == 0


def test_reviewer_snapshot_omits_rubric_dimension_without_model_score(
    client, admin_headers, reviewer_headers, monkeypatch
):
    from app.services import submission_reviews

    session_id = _create_scored_review_session(client, admin_headers, reviewer_headers)
    report = scoring_repository.get_report(UUID(session_id))
    assert report is not None
    missing_key = next(iter(report.score_result.dimension_scores))
    report.score_result.dimension_scores.pop(missing_key)
    monkeypatch.setattr(submission_reviews.scoring_repository, "get_report", lambda _: report)

    names = {row.name for row in submission_reviews._rubric_for_session(UUID(session_id))}
    assert missing_key.replace("_", " ").title() not in names


def test_reviewer_bias_omits_dimensions_without_matching_model_score(client) -> None:
    from app.services import employer_read_models
    from test_staff_read_queries import seed_staff_run

    seed_staff_run(2)
    for review in store.submission_reviews.values_where(tenant_id="tenant_a"):
        store.submission_reviews[review["id"]] = review | {
            "dimension_scores": [{"name": "Legacy dimension", "score": 4, "weight": 100}],
        }
    assert employer_read_models.reviewer_profile("tenant_a", "staff").dim_bias == []


def test_reviewer_evidence_highlight_is_append_only_and_rehydrates_in_snapshot(
    client,
    admin_headers,
    reviewer_headers,
) -> None:
    session_id = _create_scored_review_session(client, admin_headers, reviewer_headers)
    session = session_repository.get_session(UUID(session_id))
    assert session is not None and session.final_response is not None
    selected_text = "Recommendation"
    start_offset = session.final_response.index(selected_text)

    created = client.post(
        f"/v1/submissions/{session_id}/evidence-highlights",
        headers=reviewer_headers,
        json={
            "tone": "quote",
            "start_offset": start_offset,
            "end_offset": start_offset + len(selected_text),
        },
    )

    assert created.status_code == 201, created.text
    created_payload = created.json()
    assert created_payload["session_id"] == session_id
    assert created_payload["reviewer_id"] == "hiring_specialist_1"
    assert created_payload["tone"] == "quote"
    assert created_payload["text"] == selected_text

    event = session_repository.list_events(UUID(session_id))[-1]
    assert event["event_type"] == "reviewer_evidence_highlight_added"
    assert event["actor"] == "reviewer"
    assert "text" not in event["payload"]
    assert event["payload"]["source_field"] == "sessions.final_response"

    snapshot = client.get(f"/v1/submissions/{session_id}", headers=reviewer_headers)
    assert snapshot.status_code == 200
    spans = snapshot.json()["memo"]["sections"][0]["spans"]
    assert spans[0] == {
        "annotation_id": created_payload["id"],
        "tone": "quote",
        "text": selected_text,
    }
    assert "".join(span if isinstance(span, str) else span["text"] for span in spans) == session.final_response

    overlap = client.post(
        f"/v1/submissions/{session_id}/evidence-highlights",
        headers=reviewer_headers,
        json={
            "tone": "flag",
            "start_offset": start_offset,
            "end_offset": start_offset + len(selected_text),
        },
    )
    assert overlap.status_code == 409
    assert "overlap" in overlap.json()["detail"].lower()

    session_repository.save_session(session.model_copy(update={"final_response": None}))
    after_purge = client.get(
        f"/v1/submissions/{session_id}",
        headers=reviewer_headers,
    )
    assert after_purge.status_code == 200
    assert after_purge.json()["memo"]["sections"][0]["spans"] == [
        "No submitted response was retained."
    ]


def test_reviewer_console_reads_a_legacy_json_memo_as_text_with_mapped_highlights(
    client,
    admin_headers,
    reviewer_headers,
) -> None:
    session_id = _create_scored_review_session(client, admin_headers, reviewer_headers)
    session = session_repository.get_session(UUID(session_id))
    memo = {
        "schema_version": "document_v1",
        "presentation_type": "document",
        "presentation": {},
        "blocks": [
            {"block_id": "memo-0", "block_type": "heading", "text": "Support memo",
             "attributes": {"level": 1}, "marks": []},
            {"block_id": "memo-1", "block_type": "paragraph", "text": 'Refund "A-12" \U0001F600 today.',
             "attributes": {}, "marks": []},
        ],
    }
    header = "## Deliverable: Decision memo\n\n### Artifact: decision_memo.md\n\n"
    stored = header + json.dumps(memo, indent=2, sort_keys=True, default=str)
    session_repository.save_session(session.model_copy(update={"final_response": stored}))
    # A highlight saved before 0.35.0 points into the stored JSON text.
    raw_start = stored.index("A-12")
    session_repository.append_events(
        UUID(session_id),
        [{
            "event_type": "reviewer_evidence_highlight_added",
            "payload": {
                "annotation_id": str(uuid4()), "reviewer_id": "hiring_specialist_1", "tone": "quote",
                "start_offset": raw_start, "end_offset": raw_start + 4,
                "source_field": "sessions.final_response",
                "content_hash": hashlib.sha256(b"A-12").hexdigest(),
            },
        }],
        producer="reviewer",
    )
    display = header + 'Support memo\n\nRefund "A-12" \U0001F600 today.'

    spans = client.get(f"/v1/submissions/{session_id}", headers=reviewer_headers).json()["memo"]["sections"][0]["spans"]
    assert "".join(span if isinstance(span, str) else span["text"] for span in spans) == display
    assert [span["text"] for span in spans if isinstance(span, dict)] == ["A-12"]

    created = client.post(
        f"/v1/submissions/{session_id}/evidence-highlights",
        headers=reviewer_headers,
        json={"tone": "flag", "start_offset": display.index("today"), "end_offset": display.index("today") + 5},
    )
    assert created.status_code == 201, created.text
    assert created.json()["text"] == "today"
    event = session_repository.list_events(UUID(session_id))[-1]["payload"]
    assert stored[event["start_offset"]:event["end_offset"]] == "today"

    spans = client.get(f"/v1/submissions/{session_id}", headers=reviewer_headers).json()["memo"]["sections"][0]["spans"]
    assert [span["text"] for span in spans if isinstance(span, dict)] == ["A-12", "today"]


def test_void_submission_is_not_reviewable_or_counted_in_calibration(
    client,
    admin_headers,
    reviewer_headers,
) -> None:
    session_id = _create_scored_review_session(
        client,
        admin_headers,
        reviewer_headers,
    )
    first_review = client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=reviewer_headers,
        json={
            "dimension_scores": [
                {
                    "name": "Structured reasoning",
                    "weight": 100,
                    "score": 4,
                },
            ],
            "decision": "approved",
            "reviewer_note": "Recorded before the session was voided.",
        },
    )
    assert first_review.status_code == 201

    _void_session(session_id)

    snapshot = client.get(
        f"/v1/submissions/{session_id}",
        headers=reviewer_headers,
    )
    assert snapshot.status_code == 404
    assert snapshot.json()["detail"] == "Submission not found"

    second_reviewer_token = provisioned_access_token(
        role="hiring_specialist",
        user_id="hiring_specialist_2",
        tenant_id="tenant_a",
    ).access_token
    second_reviewer_headers = {
        "Authorization": f"Bearer {second_reviewer_token}"
    }
    review_after_void = client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=second_reviewer_headers,
        json={
            "dimension_scores": [
                {
                    "name": "Structured reasoning",
                    "weight": 100,
                    "score": 3,
                },
            ],
            "decision": "approved",
            "reviewer_note": "A void session must reject new ratings.",
        },
    )
    assert review_after_void.status_code == 404
    assert review_after_void.json()["detail"] == "Submission not found"

    cohort = client.get(
        "/v1/calibration/cohorts/default",
        headers=reviewer_headers,
    )
    assert cohort.status_code == 200
    assert cohort.json()["n_sessions"] == 0
    assert cohort.json()["n_raters"] == 0
    assert cohort.json()["submissions"] == []
    assert cohort.json()["matrix"] == []


def test_submission_review_uses_frozen_rubric_and_case_after_authoring_edit(
    client,
    admin_headers,
    reviewer_headers,
) -> None:
    session_id = _create_scored_review_session(
        client,
        admin_headers,
        reviewer_headers,
    )
    session = session_repository.get_session(UUID(session_id))
    assert session is not None
    frozen = session.instrument_snapshot
    family = case_repository.get_task_family(session.task_family_id)
    assert family is not None
    case = case_repository.get_case(family.case_id)
    assert case is not None
    rubric = case_repository.get_rubric(family.rubric_id)
    assert rubric is not None
    assert rubric.dimensions

    case_repository.save_case(
        case.model_copy(update={"title": "Edited current-row review case"})
    )
    case_repository.save_rubric(
        rubric.model_copy(
            update={
                "dimensions": [
                    rubric.dimensions[0].model_copy(
                        update={
                            "key": "edited_current_row_dimension",
                            "anchor": "Edited current-row review anchor",
                        }
                    )
                ]
            }
        ), owner_tenant_id=session.tenant_id
    )

    snapshot = client.get(
        f"/v1/submissions/{session_id}",
        headers=reviewer_headers,
    )

    assert snapshot.status_code == 200, snapshot.text
    payload = snapshot.json()
    # Rows are the frozen dimensions that carry a steps score.
    expected = [d["key"].title() for d in frozen["rubric"]["dimensions"] if d["key"] in STEPS_LEVELS]
    assert len(expected) == 4 and [row["name"] for row in payload["rubric"]] == expected
    assert payload["memo"]["case_label"] == frozen["case"]["title"]


def test_submission_review_allows_second_rater_after_queue_resolution(client, admin_headers, reviewer_headers):
    session_id = _create_scored_review_session(client, admin_headers, reviewer_headers)
    first = client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=reviewer_headers,
        json={
            "dimension_scores": [
                {"name": "Structured reasoning", "weight": 50, "score": 4},
                {"name": "Communication", "weight": 50, "score": 5},
            ],
            "decision": "approved",
            "reviewer_note": "First rater confirmed the core evidence.",
        },
    )
    assert first.status_code == 201

    same_reviewer_snapshot = client.get(f"/v1/submissions/{session_id}", headers=reviewer_headers)
    assert same_reviewer_snapshot.status_code == 200
    same_reviewer_payload = same_reviewer_snapshot.json()
    assert same_reviewer_payload["item"]["status"] == "calibration_followup"
    assert same_reviewer_payload["item"]["reviewer_count"] == 1
    assert same_reviewer_payload["item"]["required_reviewer_count"] == 2
    assert same_reviewer_payload["item"]["current_user_has_reviewed"] is True

    second_reviewer_token = provisioned_access_token(
        role="hiring_specialist",
        user_id="hiring_specialist_2",
        tenant_id="tenant_a",
    ).access_token
    second_reviewer_headers = {"Authorization": f"Bearer {second_reviewer_token}"}
    followup_snapshot = client.get(f"/v1/submissions/{session_id}", headers=second_reviewer_headers)
    assert followup_snapshot.status_code == 200
    followup_payload = followup_snapshot.json()
    assert followup_payload["item"]["status"] == "calibration_followup"
    assert followup_payload["item"]["reviewer_count"] == 1
    assert followup_payload["item"]["required_reviewer_count"] == 2
    assert followup_payload["item"]["current_user_has_reviewed"] is False
    assert followup_payload["queue_position"] == 1
    assert followup_payload["queue_total"] == 1
    assert followup_payload["memo"]["word_count"] > 5
    assert followup_payload["rubric"]

    second = client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=second_reviewer_headers,
        json={
            "dimension_scores": [
                {"name": "Structured reasoning", "weight": 50, "score": 3},
                {"name": "Communication", "weight": 50, "score": 4},
            ],
            "decision": "approved",
            "reviewer_note": "Second rater saw weaker structure but acceptable communication.",
        },
    )
    assert second.status_code == 201
    assert second.json()["reviewer_id"] == "hiring_specialist_2"
    assert second.json()["composite_score"] == 3.5

    duplicate_second = client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=second_reviewer_headers,
        json={
            "dimension_scores": [{"name": "Structured reasoning", "weight": 100, "score": 3}],
            "decision": "approved",
            "reviewer_note": "Duplicate second rater.",
        },
    )
    assert duplicate_second.status_code == 409
    assert "already has a submitted review from this reviewer" in duplicate_second.json()["detail"]

    cohort = client.get("/v1/calibration/cohorts/default", headers=reviewer_headers)
    assert cohort.status_code == 200
    payload = cohort.json()
    assert [reviewer["id"] for reviewer in payload["reviewers"]] == [
        "hiring_specialist_1",
        "hiring_specialist_2",
    ]
    assert payload["submissions"] == [{"id": session_id, "anchor": False, "median": 4.0}]
    assert payload["matrix"] == [[4.5], [3.5]]
    assert "agreement_status" not in payload
    assert payload["n_sessions"] == 1
    assert payload["n_raters"] == 2
    assert payload["n_complete_pairs"] == 1
    _assert_no_kappa(payload)
    assert payload["dimensions"]
    assert all(set(dimension) == {"dim", "n"} for dimension in payload["dimensions"])
    assert all(dimension["n"] == 2 for dimension in payload["dimensions"])

    human_review = client.get(f"/v1/reports/{session_id}/human-review", headers=reviewer_headers)
    assert human_review.status_code == 200
    human_payload = human_review.json()
    assert human_payload["reviewer_id"] == "calibration_panel"
    assert human_payload["override_overall_score"] == 0.8
    assert human_payload["dimension_overrides"]["Structured reasoning"] == 0.7
    assert "First rater confirmed" in human_payload["notes_markdown"]
    assert "Second rater saw weaker" in human_payload["notes_markdown"]


def test_employer_review_queue_lists_assessment_calibration_followup_after_first_rater(
    client,
    admin_headers,
    reviewer_headers,
):
    session_id = _create_scored_review_session(client, admin_headers, reviewer_headers)
    _mark_session_as_assessment_participant(session_id)

    first = client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=reviewer_headers,
        json={
            "dimension_scores": [
                {"name": "Structured reasoning", "weight": 50, "score": 4},
                {"name": "Communication", "weight": 50, "score": 5},
            ],
            "decision": "approved",
            "reviewer_note": "First rater confirmed the assessment evidence.",
        },
    )
    assert first.status_code == 201

    employer_queue = client.get("/v1/employer/review-queue", headers=reviewer_headers)
    assert employer_queue.status_code == 200
    followups = [
        item
        for item in employer_queue.json()["items"]
        if item["session_id"] == session_id
    ]
    assert len(followups) == 1
    assert followups[0]["status"] == "calibration_followup"
    assert followups[0]["candidate_label"] == "Assessment Calibration Candidate"
    assert followups[0]["candidate_email"] == "assessment-calibration@example.test"
    assert followups[0]["category"] == "Calibration"
    assert followups[0]["reason"] == "Additional human rater requested for assessment calibration coverage."
    assert followups[0]["score_out_of_5"] in range(0, 6)
    assert "score" not in followups[0]
    assert followups[0]["reviewer_count"] == 1
    assert followups[0]["required_reviewer_count"] == 2
    assert followups[0]["current_user_has_reviewed"] is True
    assert UUID(followups[0]["session_id"])

    second_reviewer_token = provisioned_access_token(
        role="hiring_specialist",
        user_id="hiring_specialist_2",
        tenant_id="tenant_a",
    ).access_token
    second_reviewer_headers = {"Authorization": f"Bearer {second_reviewer_token}"}
    second_reviewer_queue = client.get("/v1/employer/review-queue", headers=second_reviewer_headers)
    assert second_reviewer_queue.status_code == 200
    second_followups = [
        item
        for item in second_reviewer_queue.json()["items"]
        if item["session_id"] == session_id
    ]
    assert len(second_followups) == 1
    assert second_followups[0]["reviewer_count"] == 1
    assert second_followups[0]["required_reviewer_count"] == 2
    assert second_followups[0]["current_user_has_reviewed"] is False


def test_employer_review_queue_lists_unrated_scored_assessment_runs_for_calibration(
    client,
    admin_headers,
    reviewer_headers,
):
    session_id = _create_scored_review_session(client, admin_headers, reviewer_headers)
    _remove_review_queue_item(session_id)
    _mark_session_as_assessment_participant(session_id)

    employer_queue = client.get("/v1/employer/review-queue", headers=reviewer_headers)
    assert employer_queue.status_code == 200
    followups = [
        item
        for item in employer_queue.json()["items"]
        if item["session_id"] == session_id
    ]
    assert len(followups) == 1
    assert followups[0]["status"] == "calibration_followup"
    assert followups[0]["candidate_label"] == "Assessment Calibration Candidate"
    assert followups[0]["category"] == "Calibration"
    assert followups[0]["reviewer_count"] == 0
    assert followups[0]["required_reviewer_count"] == 2
    assert followups[0]["current_user_has_reviewed"] is False


def test_submission_review_allows_initial_assessment_calibration_rating_without_persisted_queue_item(
    client,
    admin_headers,
    reviewer_headers,
):
    session_id = _create_scored_review_session(client, admin_headers, reviewer_headers)
    _remove_review_queue_item(session_id)
    _mark_session_as_assessment_participant(session_id)

    review = client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=reviewer_headers,
        json={
            "dimension_scores": [
                {"name": "Structured reasoning", "weight": 50, "score": 4},
                {"name": "Communication", "weight": 50, "score": 5},
            ],
            "decision": "approved",
            "reviewer_note": "Initial assessment calibration rater linked evidence to the score.",
        },
    )

    assert review.status_code == 201
    assert review.json()["reviewer_id"] == "hiring_specialist_1"

    employer_queue = client.get("/v1/employer/review-queue", headers=reviewer_headers)
    assert employer_queue.status_code == 200
    followups = [
        item
        for item in employer_queue.json()["items"]
        if item["session_id"] == session_id
    ]
    assert len(followups) == 1
    assert followups[0]["reviewer_count"] == 1
    assert followups[0]["current_user_has_reviewed"] is True


def test_submission_review_requires_reviewer_rationale(client, admin_headers, reviewer_headers):
    session_id = _create_scored_review_session(client, admin_headers, reviewer_headers)

    review = client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=reviewer_headers,
        json={
            "dimension_scores": [
                {"name": "Structured reasoning", "weight": 100, "score": 4},
            ],
            "decision": "approved",
            "reviewer_note": " ",
        },
    )

    assert review.status_code == 422
    assert review.json()["detail"] == "Submission review rationale is required"


def test_calibration_cohort_reflects_persisted_reviews_and_tenant_scope(client, admin_headers, reviewer_headers):
    from app.services.calibration_records import get_calibration_record_for_session

    session_id = _create_scored_review_session(client, admin_headers, reviewer_headers)
    submitted = client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=reviewer_headers,
        json={
            "dimension_scores": [
                {"name": "Structured reasoning", "weight": 50, "score": 4},
                {"name": "Communication", "weight": 50, "score": 5},
            ],
            "decision": "approved",
            "reviewer_note": "Calibration should include this review.",
        },
    )
    assert submitted.status_code == 201
    calibration_record = get_calibration_record_for_session(session_id, tenant_id="tenant_a")
    assert calibration_record is not None
    assert calibration_record["review_id"] == submitted.json()["id"]
    assert calibration_record["reviewer_id"] == "hiring_specialist_1"

    cohort = client.get("/v1/calibration/cohorts/default", headers=reviewer_headers)
    assert cohort.status_code == 200
    payload = cohort.json()
    assert payload["cohort_id"] == "default"
    assert payload["submissions"][0]["id"] == session_id
    assert payload["reviewers"][0]["id"] == "hiring_specialist_1"
    assert payload["matrix"] == [[4.5]]
    assert payload["dimensions"]
    assert payload["anchors"] == []

    ensure_organization("tenant_b")
    other_tenant = provisioned_access_token(
        role="hiring_specialist", user_id="hiring_specialist_2", tenant_id="tenant_b"
    ).access_token
    cross_tenant = client.get(
        f"/v1/submissions/{session_id}",
        headers={"Authorization": f"Bearer {other_tenant}"},
    )
    assert cross_tenant.status_code == 404


def test_reviewer_profile_reflects_submitted_reviews_and_tenant_scope(client, admin_headers, reviewer_headers):
    session_id = _create_scored_review_session(client, admin_headers, reviewer_headers)
    submitted = client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=reviewer_headers,
        json={
            "dimension_scores": [
                {"name": "Structured reasoning", "weight": 30, "score": 4},
                {"name": "Data interpretation", "weight": 25, "score": 3},
                {"name": "Commercial judgment", "weight": 25, "score": 4},
                {"name": "Communication", "weight": 20, "score": 5},
            ],
            "decision": "approved",
            "reviewer_note": "Reviewer profile should include this review.",
        },
    )
    assert submitted.status_code == 201

    source_session = session_repository.get_session(UUID(session_id))
    assert source_session is not None
    void_session_id = uuid4()
    session_repository.save_session(
        source_session.model_copy(
            update={
                "id": void_session_id,
                "candidate_id": "void_profile_counter_candidate",
                "status": "void",
            }
        )
    )
    stale_queue_item = ReviewQueueItem(
        session_id=void_session_id,
        tenant_id="tenant_a",
        status="open",
        reason="Stale open row for a void session.",
        created_by="score-worker",
    )
    store.review_queue[void_session_id] = stale_queue_item.model_dump(
        mode="json"
    )

    profile = client.get("/v1/employer/reviewers/hiring_specialist_1", headers=reviewer_headers)
    assert profile.status_code == 200
    payload = profile.json()
    assert payload["header"]["reviewer_id"] == "hiring_specialist_1"
    assert payload["header"]["initials"] == "HS"
    assert payload["header"]["status"] == "onboarding"
    assert len(payload["kpis"]) == 4
    median_kpi = next(k for k in payload["kpis"] if k["label"] == "Median score")
    assert "." not in median_kpi["value"]
    _assert_no_kappa(payload)
    assert payload["dim_bias"] == []
    assert payload["activity"][0]["verb"] == "scored"
    assert payload["activity"][0]["obj"] == "Identity unavailable"
    assert payload["queue"]["pending"] == 0
    assert payload["queue"]["done_count"] == 1
    assert payload["queue"]["done_of"] == 1
    assert payload["cohorts"]
    assert payload["top_anchors"] == []

    ensure_organization("tenant_b")
    other_tenant = provisioned_access_token(
        role="hiring_specialist", user_id="hiring_specialist_2", tenant_id="tenant_b"
    ).access_token
    cross_tenant = client.get(
        "/v1/employer/reviewers/hiring_specialist_1",
        headers={"Authorization": f"Bearer {other_tenant}"},
    )
    assert cross_tenant.status_code == 404


def test_anchor_detail_reflects_dimension_scores_and_tenant_scope(client, admin_headers, reviewer_headers):
    session_id = _create_scored_review_session(client, admin_headers, reviewer_headers)
    submitted = client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=reviewer_headers,
        json={
            "dimension_scores": [
                {"name": "Structured reasoning", "weight": 30, "score": 4},
                {"name": "Data interpretation", "weight": 25, "score": 3},
                {"name": "Commercial judgment", "weight": 25, "score": 4},
                {"name": "Communication", "weight": 20, "score": 5},
            ],
            "decision": "approved",
            "reviewer_note": "Anchor detail should show this citation.",
        },
    )
    assert submitted.status_code == 201

    detail = client.get("/v1/employer/anchors/structured_reasoning", headers=reviewer_headers)
    assert detail.status_code == 200
    payload = detail.json()
    assert payload["header"]["anchor_id"] == "structured_reasoning"
    assert payload["header"]["label"] == "Structured reasoning"
    assert payload["header"]["status"] == "active"
    assert payload["canonical_text"]
    assert payload["band"] == {"lo": 4.0, "hi": 5.0}
    assert len(payload["histogram"]) == 13
    assert payload["histogram_summary"].startswith("n = 1")
    assert payload["citations"][0]["submission_id"] == session_id
    assert payload["citations"][0]["reviewer_initials"] == "HS"
    assert payload["citations"][0]["score"] == 4.0
    assert payload["citations"][0]["flag"] is None
    assert all(row["label"] != "Agreement (κ)" for row in payload["health"])
    _assert_no_kappa(payload)
    assert payload["cohort_usage"][0]["cohort_id"] == "default"
    assert payload["lineage"][0]["latest"] is True

    missing = client.get("/v1/employer/anchors/missing_anchor", headers=reviewer_headers)
    assert missing.status_code == 404

    ensure_organization("tenant_b")
    other_tenant = provisioned_access_token(
        role="hiring_specialist", user_id="hiring_specialist_2", tenant_id="tenant_b"
    ).access_token
    cross_tenant = client.get(
        "/v1/employer/anchors/structured_reasoning",
        headers={"Authorization": f"Bearer {other_tenant}"},
    )
    assert cross_tenant.status_code == 404


def test_employer_anchor_uses_frozen_rubric_after_authoring_edit(
    client,
    admin_headers,
    reviewer_headers,
) -> None:
    session_id = _create_scored_review_session(
        client,
        admin_headers,
        reviewer_headers,
    )
    session = session_repository.get_session(UUID(session_id))
    assert session is not None
    frozen_dimension = session.instrument_snapshot["rubric"]["dimensions"][0]
    dimension_key = str(frozen_dimension["key"])
    dimension_name = dimension_key.replace("_", " ").title()
    submitted = client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=reviewer_headers,
        json={
            "dimension_scores": [
                {"name": dimension_name, "weight": 100, "score": 4},
            ],
            "decision": "approved",
            "reviewer_note": "Frozen anchor regression.",
        },
    )
    assert submitted.status_code == 201, submitted.text

    family = case_repository.get_task_family(session.task_family_id)
    assert family is not None
    rubric = case_repository.get_rubric(family.rubric_id)
    assert rubric is not None
    case_repository.save_rubric(
        rubric.model_copy(
            update={
                "dimensions": [
                    dimension.model_copy(
                        update={
                            "anchor": "Edited current-row employer anchor"
                        }
                    )
                    if dimension.key == dimension_key
                    else dimension
                    for dimension in rubric.dimensions
                ]
            }
        ), owner_tenant_id=session.tenant_id
    )

    detail = client.get(
        f"/v1/employer/anchors/{dimension_key}",
        headers=reviewer_headers,
    )

    assert detail.status_code == 200, detail.text
    assert detail.json()["canonical_text"] == frozen_dimension["anchor"]
