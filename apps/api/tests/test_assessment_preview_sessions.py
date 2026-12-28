from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException

from family_unit import attach_unit
from helpers import create_frozen_session
from steps_served import serve_steps
from app.core.security import UserContext, issue_access_token
from app.services.calibration_records import ensure_default_cohort
from app.services.candidate_workspace import workspace_service
from app.services.jobs import (
    process_jobs_until_empty,
    submit_job,
)
from app.repositories.runtime import session_repository
from submission_fixtures import ensure_live_score_job_for_session
from app.repositories.store import store
from app.services.workers import touch_worker_heartbeat
from generated_family import authored_draft


def _draft_generated_family(client, admin_headers) -> dict:
    intake = client.post(
        "/v1/business-context/packs",
        headers=admin_headers,
        json={
            "name": "Preview Operations Lead",
            "role_focus": "operations_lead",
            "role_context": {
                "role_level": "manager",
                "business_unit": "Operations",
                "tools": ["dashboard_workspace", "copilot"],
            },
            "job_description": "Review operational evidence and write an action memo.",
            "core_task_description": (
                "Inspect the provided evidence, check the draft, and write a concise memo."
            ),
            "materials_hints": [
                {
                    "name": "operations_snapshot.csv",
                    "hint": "operations_snapshot.csv",
                },
                {"name": "policy_excerpt.md", "hint": "policy_excerpt.md"},
                {"name": "memo_template.md", "hint": "memo_template.md"},
            ],
            "constraints": {
                "timebox_minutes": 30,
                "synthetic_only": True,
                "primary_block_id": "policy_judgment",
            },
        },
    )
    assert intake.status_code == 201
    accepted = client.post(
        f"/v1/business-context/packs/{intake.json()['id']}/draft-task-family",
        headers={**admin_headers, "Idempotency-Key": "g7-preview-family"},
        json=authored_draft("operations_snapshot.csv", "policy_excerpt.md"),
    )
    assert accepted.status_code == 202
    process_jobs_until_empty()
    result = client.get(
        f"/v1/jobs/{accepted.json()['job_id']}/result",
        headers=admin_headers,
    )
    assert result.status_code == 200
    family = result.json()["result"]["task_family"]
    assert family["status"] == "generated"
    source_pack_id = family["generation_diagnostics"]["source_pack_id"]
    source_pack = client.get(
        f"/v1/source-packs/{source_pack_id}",
        headers=admin_headers,
    )
    assert source_pack.status_code == 200, source_pack.text
    materials = source_pack.json()["materials"]
    for material in materials:
        material["metadata"].pop("is_placeholder", None)
    materials.append(
        {
            "id": "action_memo",
            "title": "action_memo.md",
            "content": "# AI draft action memo",
            "metadata": {
                "candidate_visible": True,
                "path": "action_memo.md",
                "artifact_type": "md",
                "deliverable": "action_memo",
                "deliverable_label": "Action memo",
                "ai_draft": True,
            },
        }
    )
    curated = client.patch(
        f"/v1/source-packs/{source_pack_id}",
        headers=admin_headers,
        json={"materials": materials},
    )
    assert curated.status_code == 200, curated.text
    attach_unit(family["id"], roles=False)
    return family


def _create_preview(client, admin_headers, family: dict) -> dict:
    response = client.post(
        f"/v1/task-families/{family['id']}/preview-session",
        headers=admin_headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _candidate_headers(candidate_id: str) -> dict[str, str]:
    token = issue_access_token(
        role="candidate",
        user_id=candidate_id,
        tenant_id="tenant_a",
    ).access_token
    return {"Authorization": f"Bearer {token}"}


def _submit_and_score_preview(client, launch: dict) -> dict[str, str]:
    candidate_headers = _candidate_headers(launch["candidate_id"])
    session_id = launch["session_id"]

    workspace = client.get(
        f"/v1/sessions/{session_id}/workspace/artifacts",
        headers=candidate_headers,
    )
    assert workspace.status_code == 200, workspace.text
    deliverables = [
        artifact
        for artifact in workspace.json()["items"]
        if artifact["status"] == "active"
    ]
    assert deliverables
    for artifact in deliverables:
        workspace_service.append_revision(
            artifact_id=artifact["artifact_id"],
            base_revision_id=artifact["latest_revision_id"],
            content=(
                f"{artifact['latest_revision']['content']}\n\n"
                "Candidate-reviewed revision for preview submission."
            ),
            created_by_actor="candidate",
        )
        deliverable_key = artifact["latest_revision"]["metadata"]["material_id"]
        selected = client.put(
            (
                f"/v1/sessions/{session_id}/workspace/deliverables/"
                f"{deliverable_key}/selection"
            ),
            headers=candidate_headers,
            json={"artifact_id": artifact["artifact_id"]},
        )
        assert selected.status_code == 200, selected.text

    acknowledged = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=candidate_headers,
        json={
            "events": [
                {
                    "event_type": "candidate_preflight_acknowledged",
                    "payload": {
                    },
                }
            ]
        },
    )
    assert acknowledged.status_code == 202, acknowledged.text

    touch_worker_heartbeat("preview-score-worker")
    submitted = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={
            "final_response": (
                "I reviewed the evidence, prioritized the operational risk, "
                "and documented the next action with an accountable owner."
            )
        },
    )
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "submitted"
    score_job_id = submitted.json()["score_job_id"]
    assert score_job_id

    pending = client.get(
        f"/v1/sessions/{session_id}/scoring-job",
        headers=candidate_headers,
    )
    assert pending.status_code == 200, pending.text
    assert pending.json()["status"] == "pending"
    assert pending.json()["job_id"] == score_job_id

    # Store and serve the preview result that its score job writes.
    session = session_repository.get_session(UUID(session_id))
    session_repository.save_session(session.model_copy(update={"status": "scored"}))
    serve_steps(session.id)
    return candidate_headers


def test_assessment_submit_checks_worker_readiness_before_mutation(
    client,
    candidate_headers,
    monkeypatch,
) -> None:
    session = create_frozen_session(
        candidate_id="candidate_1",
        status="active",
        policy={"assessment_mode": "assessment"},
    )
    acknowledged = client.post(
        f"/v1/sessions/{session.id}/events",
        headers=candidate_headers,
        json={
            "events": [
                {
                    "event_type": "candidate_preflight_acknowledged",
                    "payload": {},
                }
            ]
        },
    )
    assert acknowledged.status_code == 202, acknowledged.text

    def reject_unready_worker(_tenant_id: str) -> None:
        raise HTTPException(status_code=409, detail="scoring worker not ready")

    monkeypatch.setattr(
        "app.api.v1.endpoints.sessions.require_candidate_scoring_worker_ready",
        reject_unready_worker,
    )

    submitted = client.post(
        f"/v1/sessions/{session.id}/submit",
        headers=candidate_headers,
        json={"final_response": "A complete assessment response."},
    )

    assert submitted.status_code == 409, submitted.text
    persisted = session_repository.get_session(session.id)
    assert persisted is not None
    assert persisted.status == "active"
    assert all(
        event["event_type"] != "session_submitted"
        for event in session_repository.list_events(session.id)
    )


def test_assessment_submit_retry_recovers_missing_live_score_job(
    client,
    candidate_headers,
) -> None:
    session = create_frozen_session(
        candidate_id="candidate_1",
        status="submitted",
        final_response="A complete assessment response.",
        policy={"assessment_mode": "assessment"},
    )
    touch_worker_heartbeat("preview-score-worker")

    retried = client.post(
        f"/v1/sessions/{session.id}/submit",
        headers=candidate_headers,
        json={"final_response": "A complete assessment response."},
    )

    assert retried.status_code == 200, retried.text
    assert retried.json()["score_job_id"]


def test_assessment_submit_retry_returns_submit_owned_job_after_fixture_job(
    client,
    candidate_headers,
) -> None:
    session = create_frozen_session(
        candidate_id="candidate_1",
        status="submitted",
        final_response="A complete assessment response.",
        policy={"assessment_mode": "assessment"},
    )
    candidate = UserContext(
        role="candidate",
        user_id="candidate_1",
        organization_id="tenant_a",
        org_slug="tenant-a",
    )
    live_job = ensure_live_score_job_for_session(session=session, user=candidate)
    fixture_job = submit_job(
        job_type="score",
        target_type="session",
        target_id=session.id,
        user=UserContext(
            role="hiring_specialist",
            user_id="reviewer_1",
            organization_id="tenant_a",
            org_slug="tenant-a",
        ),
        request_payload={
            "session_id": str(session.id),
            "mode": "fixture",
            "template_id": None,
        },
        idempotency_key=f"fixture-after-submit-{session.id}",
    )

    retried = client.post(
        f"/v1/sessions/{session.id}/submit",
        headers=candidate_headers,
        json={"final_response": "A complete assessment response."},
    )

    assert retried.status_code == 200, retried.text
    assert retried.json()["score_job_id"] == str(live_job.job_id)
    assert retried.json()["score_job_id"] != str(fixture_job.job_id)


def test_staff_preview_launches_unpublished_family_through_real_session_path(
    client,
    admin_headers,
):
    family = _draft_generated_family(client, admin_headers)
    launch = _create_preview(client, admin_headers, family)
    assert launch["is_preview"] is True
    assert launch["run_id"] is None
    assert launch["session_start_url"] == f"/session/{launch['session_id']}/start"

    session = session_repository.get_session(UUID(launch["session_id"]))
    assert session is not None
    assert session.is_preview is True
    assert session.policy["dictation_mode"] == "internal_test"
    assert str(session.task_family_id) == family["id"]
    participant = store.assessment_participants[UUID(launch["participant_id"])]
    assert participant["is_preview"] is True
    assert participant["run_id"] is None
    assert participant["task_family_id"] == family["id"]


def test_unpublished_preview_runs_workspace_submit_score_and_feedback_e2e(
    client,
    admin_headers,
):
    family = _draft_generated_family(client, admin_headers)

    real_run = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Unpublished family must not back a real run",
            "task_family_id": family["id"],
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert real_run.status_code == 409

    launch = _create_preview(client, admin_headers, family)
    candidate_headers = _submit_and_score_preview(client, launch)
    from helpers import submit_self_assessment
    submit_self_assessment(client, launch["session_id"], candidate_headers)

    feedback = client.get(
        f"/v1/assessment-sessions/{launch['session_id']}/debrief",
        headers=candidate_headers,
    )
    assert feedback.status_code == 200, feedback.text
    payload = feedback.json()
    assert payload["session_id"] == launch["session_id"]
    assert payload["run_id"] is None
    assert payload["fluency_sections"]
    assert payload["next_attempt_start_url"] is None

    session = session_repository.get_session(UUID(launch["session_id"]))
    assert session is not None
    assert session.status == "scored"
    assert session.is_preview is True


def test_preview_is_excluded_from_operational_counts_exports_and_review_queue(
    client,
    admin_headers,
):
    family = _draft_generated_family(client, admin_headers)
    launch = _create_preview(client, admin_headers, family)
    _submit_and_score_preview(client, launch)
    session_id = launch["session_id"]
    session_uuid = UUID(session_id)

    now = datetime.now(timezone.utc).isoformat()
    store.review_queue[session_uuid] = {
        "session_id": session_id,
        "tenant_id": "tenant_a",
        "status": "open",
        "reason": "preview must stay private",
        "created_by": "test",
        "created_at": now,
        "updated_at": now,
    }
    review_id = uuid4()
    score_payload = {
        "id": str(review_id),
        "tenant_id": "tenant_a",
        "cohort_id": "default",
        "session_id": session_id,
        "review_id": str(review_id),
        "reviewer_id": "preview_reviewer",
        "composite_score": 4.0,
        "dimension_scores": [
            {"name": "Structured reasoning", "weight": 100, "score": 4}
        ],
        "created_at": now,
    }
    store.submission_reviews[review_id] = {
        **score_payload,
        "decision": "approved",
        "reviewer_note": "Preview-only review.",
        "updated_at": now,
    }
    ensure_default_cohort("tenant_a")
    store.calibration_scores[review_id] = score_payload
    store.human_reviews[session_uuid] = {
        "session_id": session_id,
        "tenant_id": "tenant_a",
        "review_status": "overridden",
        "notes_markdown": "Preview-only human review.",
        "tags": [],
        "override_overall_score": 0.8,
        "dimension_overrides": {"Structured reasoning": 0.8},
        "reviewer_id": "preview_reviewer",
        "created_at": now,
        "updated_at": now,
    }

    runs = client.get("/v1/assessment-runs", headers=admin_headers)
    assert runs.status_code == 200
    assert runs.json()["items"] == []

    dashboard = client.get("/v1/employer/dashboard", headers=admin_headers)
    assert dashboard.status_code == 200
    assert dashboard.json()["scored_session_count"] == 0
    assert dashboard.json()["awaiting_review"] == 0
    assert dashboard.json()["recent_sessions"] == []

    case_detail = client.get(
        f"/v1/employer/cases/{family['case_id']}",
        headers=admin_headers,
    )
    assert case_detail.status_code == 200
    assert case_detail.json()["candidate_count"] == 0
    assert case_detail.json()["median_score_out_of_5"] is None

    candidates = client.get("/v1/employer/candidates", headers=admin_headers)
    assert candidates.status_code == 200
    assert candidates.json()["items"] == []

    reports = client.get("/v1/employer/reports", headers=admin_headers)
    assert reports.status_code == 200
    assert reports.json()["items"] == []
    assert reports.json()["total"] == 0
    assert reports.json()["stats"]["total"] == 0

    report_detail = client.get(
        f"/v1/employer/reports/{session_id}",
        headers=admin_headers,
    )
    assert report_detail.status_code == 404

    cohorts = client.get("/v1/employer/cohorts", headers=admin_headers)
    assert cohorts.status_code == 200
    assert cohorts.json()["cohorts"] == []
    assert all(
        stat["value"] == "0"
        for stat in cohorts.json()["stats"]
        if stat["label"] in {"Scored submissions", "Pending review"}
    )

    calibration = client.get(
        "/v1/calibration/assessment-sample-status?min_sessions=1",
        headers=admin_headers,
    )
    assert calibration.status_code == 200
    assert calibration.json()["scored_assessment_session_count"] == 0

    calibration_cohort = client.get(
        "/v1/calibration/cohorts/default",
        headers=admin_headers,
    )
    assert calibration_cohort.status_code == 200
    assert calibration_cohort.json()["n_sessions"] == 0
    assert calibration_cohort.json()["n_raters"] == 0

    employer_queue = client.get(
        "/v1/employer/review-queue",
        headers=admin_headers,
    )
    assert employer_queue.status_code == 200
    assert employer_queue.json()["items"] == []

    submission = client.get(
        f"/v1/submissions/{session_id}",
        headers=admin_headers,
    )
    assert submission.status_code == 404

    review = client.post(
        f"/v1/submissions/{session_id}/reviews",
        headers=admin_headers,
        json={
            "dimension_scores": [
                {"name": "Structured reasoning", "weight": 100, "score": 4}
            ],
            "decision": "approved",
            "reviewer_note": "Preview must not accept operational review.",
        },
    )
    assert review.status_code == 404

    reviewer = client.get(
        "/v1/employer/reviewers/preview_reviewer",
        headers=admin_headers,
    )
    assert reviewer.status_code == 404

    anchor = client.get(
        "/v1/employer/anchors/structured_reasoning",
        headers=admin_headers,
    )
    assert anchor.status_code == 404

    dry_run = client.get(
        "/v1/dry-run-metrics/sessions.csv",
        headers=admin_headers,
    )
    assert dry_run.status_code == 200
    assert session_id not in dry_run.text

    export = client.post(
        "/v1/exports",
        headers={**admin_headers, "Idempotency-Key": "preview-export-block"},
        json={"session_id": session_id},
    )
    assert export.status_code == 404
