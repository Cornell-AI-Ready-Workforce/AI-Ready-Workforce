from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from tests_tenancy_postgres.staff_identity import provisioned_access_token
from app.schemas.contracts import Interpretation, Report, ReviewQueueItem
from app.core.assessment_runs_common import (
    ASSESSMENT_ATTEMPT_ROLE_BASELINE,
    ASSESSMENT_ATTEMPT_ROLE_FINAL_MEMO,
)
from app.services.participant_identity import (
    ParticipantIdentity,
    participant_identities_by_session,
    participant_identity_for_session,
)
from app.repositories.runtime import scoring_repository, session_repository
from app.repositories.store import store
from helpers import create_frozen_session, persist_scored_result, steps_score


def _score_and_queue(session_id: UUID) -> None:
    score = steps_score(session_id)
    persist_scored_result(
        session_id,
        score,
        report=Report(
            session_id=session_id,
            score_result=score,
            interpretation=Interpretation(summary="Ready for human review."),
        ),
    )
    scoring_repository.save_review_item(
        ReviewQueueItem(
            session_id=session_id,
            tenant_id="tenant_a",
            reason="participant_identity_regression",
            created_by="test",
        )
    )


def _participant_payload(
    *,
    participant_id: UUID,
    tenant_id: str,
    run_id: UUID,
    task_family_id: UUID,
    attempt_group_id: UUID,
    attempt_index: int,
    label: str,
    email: str,
    session_id: UUID | None,
    source_session_id: UUID | None = None,
    is_preview: bool = False,
    revoked_at: datetime | None = None,
) -> dict[str, object]:
    now = datetime.now(timezone.utc)
    return {
        "id": str(participant_id),
        "organization_id": tenant_id,
        "run_id": str(run_id),
        "task_family_id": str(task_family_id),
        "is_preview": is_preview,
        "session_id": str(session_id) if session_id is not None else None,
        "participant_label": label,
        "participant_email": email,
        "launch_token_hash": f"hash_{participant_id}",
        "launch_metadata": {},
        "attempt_group_id": str(attempt_group_id),
        "attempt_index": attempt_index,
        "attempt_role": (
            ASSESSMENT_ATTEMPT_ROLE_BASELINE
            if attempt_index == 1
            else ASSESSMENT_ATTEMPT_ROLE_FINAL_MEMO
        ),
        "source_session_id": str(source_session_id) if source_session_id is not None else None,
        "source_pack_variant": "attempt_1",
        "launch_expires_at": None,
        "score_job_id": None,
        "launched_at": now.isoformat() if session_id is not None else None,
        "submitted_at": None,
        "scored_at": None,
        "revoked_at": revoked_at.isoformat() if revoked_at is not None else None,
        "revoked_by_user_id": "admin_1" if revoked_at is not None else None,
        "revoke_reason": "withdrawn" if revoked_at is not None else None,
        "debrief_viewed_at": None,
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }


def _seed_two_attempt_assessment_identity(
    *, score_attempt_2: bool = True
) -> tuple[UUID, UUID, UUID]:
    now = datetime.now(timezone.utc)
    candidate_id = "assessment_internal_7f33"
    attempt_1 = create_frozen_session(
        candidate_id=candidate_id,
        status="scored",
        final_response="Attempt one evidence response.",
    ).model_copy(update={"created_at": now - timedelta(minutes=3), "updated_at": now - timedelta(minutes=3)})
    session_repository.save_session(attempt_1)
    attempt_2 = attempt_1.model_copy(
        deep=True,
        update={
            "id": uuid4(),
            "final_response": "Attempt two evidence response.",
            "created_at": now - timedelta(minutes=2),
            "updated_at": now - timedelta(minutes=2),
        },
    )
    revoked = attempt_1.model_copy(
        deep=True,
        update={
            "id": uuid4(),
            "candidate_id": "assessment_revoked_internal",
            "final_response": None,
            "status": "created",
            "created_at": now - timedelta(minutes=1),
            "updated_at": now - timedelta(minutes=1),
        },
    )
    session_repository.save_session(attempt_2)
    session_repository.save_session(revoked)

    _score_and_queue(attempt_1.id)
    if score_attempt_2:
        _score_and_queue(attempt_2.id)

    run_id = uuid4()
    group_id = uuid4()
    store.assessment_runs[run_id] = {
        "id": str(run_id),
        "organization_id": "tenant_a",
        "task_family_id": str(attempt_1.task_family_id),
        "attempt_keys": ["attempt_1", "attempt_2"],
        "policy": {"oral_defense_required": False},
        "title": "Identity regression assessment",
        "status": "active",
        "created_by": "test",
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    payloads = [
        _participant_payload(
            participant_id=uuid4(),
            tenant_id="tenant_a",
            run_id=run_id,
            task_family_id=attempt_1.task_family_id,
            attempt_group_id=group_id,
            attempt_index=1,
            label="Stable Assessment Candidate",
            email="stable.identity@example.test",
            session_id=attempt_1.id,
        ),
        _participant_payload(
            participant_id=uuid4(),
            tenant_id="tenant_a",
            run_id=run_id,
            task_family_id=attempt_1.task_family_id,
            attempt_group_id=group_id,
            attempt_index=2,
            label="Stable Assessment Candidate Attempt 2",
            email="stable.identity@example.test",
            session_id=attempt_2.id,
            source_session_id=attempt_1.id,
        ),
        _participant_payload(
            participant_id=uuid4(),
            tenant_id="tenant_a",
            run_id=run_id,
            task_family_id=attempt_1.task_family_id,
            attempt_group_id=group_id,
            attempt_index=0,
            label="Preview Contaminant",
            email="preview@example.test",
            session_id=None,
            is_preview=True,
        ),
        _participant_payload(
            participant_id=uuid4(),
            tenant_id="tenant_a",
            run_id=run_id,
            task_family_id=attempt_1.task_family_id,
            attempt_group_id=group_id,
            attempt_index=0,
            label="Revoked Contaminant",
            email="revoked@example.test",
            session_id=revoked.id,
            revoked_at=now,
        ),
    ]
    for payload in payloads:
        store.assessment_participants[UUID(str(payload["id"]))] = payload

    foreign = create_frozen_session(tenant_id="tenant_b", candidate_id="foreign_internal")
    foreign_run_id = uuid4()
    store.assessment_runs[foreign_run_id] = {
        "id": str(foreign_run_id),
        "organization_id": "tenant_b",
        "task_family_id": str(foreign.task_family_id),
        "attempt_keys": ["attempt_1"],
        "policy": {"oral_defense_required": False},
        "title": "Foreign identity contaminant",
        "status": "active",
        "created_by": "test",
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    foreign_payload = _participant_payload(
        participant_id=uuid4(),
        tenant_id="tenant_b",
        run_id=foreign_run_id,
        task_family_id=foreign.task_family_id,
        attempt_group_id=group_id,
        attempt_index=0,
        label="Foreign Contaminant",
        email="foreign@example.test",
        session_id=foreign.id,
    )
    store.assessment_participants[UUID(str(foreign_payload["id"]))] = foreign_payload
    return attempt_1.id, attempt_2.id, revoked.id


def test_participant_projection_exposes_resolution_and_hides_machine_fallback(client) -> None:
    resolved = ParticipantIdentity(
        candidate_label="Resolved Candidate",
        candidate_email="resolved@example.test",
        source="assessment",
    )
    unresolved_session = create_frozen_session(candidate_id="assessment_machine_123")
    unresolved = participant_identity_for_session(
        unresolved_session,
        identities_by_session={},
    )

    assert resolved.as_projection_participant() == {
        "participant_label": "Resolved Candidate",
        "participant_email": "resolved@example.test",
        "identity_resolved": True,
    }
    assert unresolved.as_projection_participant() == {
        "participant_label": "Identity unavailable",
        "participant_email": None,
        "identity_resolved": False,
    }


def test_workspace_assessment_identity_is_stable_across_employer_surfaces(
    client,
    admin_headers,
) -> None:
    attempt_1_id, attempt_2_id, revoked_id = _seed_two_attempt_assessment_identity()
    expected_ids = {str(attempt_1_id), str(attempt_2_id)}

    dashboard = client.get("/v1/employer/dashboard", headers=admin_headers)
    assert dashboard.status_code == 200
    dashboard_rows = {
        row["id"]: row for row in dashboard.json()["recent_sessions"]
        if row["id"] in expected_ids
    }
    assert set(dashboard_rows) == expected_ids
    assert {row["candidate_label"] for row in dashboard_rows.values()} == {
        "Stable Assessment Candidate"
    }
    assert str(revoked_id) not in {
        row["id"] for row in dashboard.json()["recent_sessions"]
    }

    queue = client.get("/v1/employer/review-queue", headers=admin_headers)
    assert queue.status_code == 200
    queue_rows = {
        row["session_id"]: row for row in queue.json()["items"]
        if row["session_id"] in expected_ids
    }
    assert set(queue_rows) == expected_ids
    assert {
        (row["candidate_label"], row["candidate_email"])
        for row in queue_rows.values()
    } == {("Stable Assessment Candidate", "stable.identity@example.test")}

    candidates = client.get("/v1/employer/candidates", headers=admin_headers)
    assert candidates.status_code == 200
    candidate = next(
        row for row in candidates.json()["items"]
        if row["candidate_id"] == "assessment_internal_7f33"
    )
    assert candidate["candidate_label"] == "Stable Assessment Candidate"
    assert candidate["candidate_email"] == "stable.identity@example.test"
    assert candidate["session_count"] == 2
    assert candidate["candidate_id"] == "assessment_internal_7f33"
    assert all(
        row["candidate_id"] != "assessment_revoked_internal"
        for row in candidates.json()["items"]
    )

    reports = client.get("/v1/employer/reports", headers=admin_headers)
    assert reports.status_code == 200
    report_rows = {
        row["session_id"]: row for row in reports.json()["items"]
        if row["session_id"] in expected_ids
    }
    assert set(report_rows) == expected_ids
    assert {
        (row["candidate_label"], row["candidate_email"])
        for row in report_rows.values()
    } == {("Stable Assessment Candidate", "stable.identity@example.test")}


def test_submission_fallbacks_use_canonical_workspace_assessment_identity(
    client,
    admin_headers,
    reviewer_headers,
) -> None:
    _, attempt_2_id, _ = _seed_two_attempt_assessment_identity()
    review_payload = {
        "dimension_scores": [
            {"name": "Quality", "weight": 100, "score": 4},
        ],
        "decision": "approved",
        "reviewer_note": "The submitted evidence supports this rating.",
    }
    first_review = client.post(
        f"/v1/submissions/{attempt_2_id}/reviews",
        headers=reviewer_headers,
        json=review_payload,
    )
    assert first_review.status_code == 201, first_review.text

    second_token = provisioned_access_token(
        role="hiring_specialist",
        user_id="hiring_specialist_2",
        tenant_id="tenant_a",
    ).access_token
    second_review = client.post(
        f"/v1/submissions/{attempt_2_id}/reviews",
        headers={"Authorization": f"Bearer {second_token}"},
        json={
            **review_payload,
            "reviewer_note": "A second independent rating confirms the evidence.",
        },
    )
    assert second_review.status_code == 201, second_review.text

    snapshot = client.get(
        f"/v1/submissions/{attempt_2_id}",
        headers=admin_headers,
    )
    assert snapshot.status_code == 200
    assert snapshot.json()["item"]["candidate_id"] == "assessment_internal_7f33"
    assert snapshot.json()["item"]["candidate_label"] == "Stable Assessment Candidate"
    assert snapshot.json()["item"]["candidate_email"] == "stable.identity@example.test"

    reviewer_profile = client.get(
        "/v1/employer/reviewers/hiring_specialist_1",
        headers=reviewer_headers,
    )
    assert reviewer_profile.status_code == 200
    assert reviewer_profile.json()["activity"][0]["obj"] == (
        "Stable Assessment Candidate"
    )


def test_workspace_assessment_run_is_included_in_employer_operations_accounting(
    client,
    admin_headers,
) -> None:
    attempt_1_id, attempt_2_id, revoked_id = _seed_two_attempt_assessment_identity()
    run_id = next(
        UUID(str(payload.get("id") or key))
        for key, payload in store.assessment_runs.items()
        if payload.get("organization_id") == "tenant_a"
        and payload.get("title") == "Identity regression assessment"
    )

    cohorts = client.get("/v1/employer/cohorts", headers=admin_headers)

    assert cohorts.status_code == 200
    rows = cohorts.json()["cohorts"]
    assert len(rows) == 1
    assert rows[0] == {
        "id": str(run_id),
        "role_label": "Identity regression assessment",
        "stage": "calibrating",
        "candidates": 1,
        "scored": 1,
        "flag": None,
        "owner_initials": "T",
        "destination_path": f"/assessments?run={run_id}",
    }
    stats = {row["label"]: row for row in cohorts.json()["stats"]}
    assert stats["In flight"]["value"] == "1"
    assert stats["Scored submissions"]["value"] == "2"

    reports = client.get("/v1/employer/reports", headers=admin_headers)

    assert reports.status_code == 200
    assert reports.json()["total"] == 2
    assert reports.json()["total_runs_scanned"] == 1
    assert {row["session_id"] for row in reports.json()["items"]} == {
        str(attempt_1_id),
        str(attempt_2_id),
    }
    assert str(revoked_id) not in {
        row["session_id"] for row in reports.json()["items"]
    }


def test_two_attempt_assessment_stays_in_scoring_until_final_attempt_is_scored(
    client,
    admin_headers,
) -> None:
    _seed_two_attempt_assessment_identity(score_attempt_2=False)

    cohorts = client.get("/v1/employer/cohorts", headers=admin_headers)

    assert cohorts.status_code == 200
    rows = cohorts.json()["cohorts"]
    assert len(rows) == 1
    assert rows[0]["stage"] == "scoring"
    assert rows[0]["candidates"] == 1
    assert rows[0]["scored"] == 0
    stats = {row["label"]: row for row in cohorts.json()["stats"]}
    assert stats["Scored submissions"]["value"] == "1"


def test_revoking_unlaunched_second_attempt_completes_scored_group(
    client,
    admin_headers,
) -> None:
    _seed_two_attempt_assessment_identity(score_attempt_2=False)
    participant_id, attempt_2 = next(
        (participant_id, payload)
        for participant_id, payload in store.assessment_participants.items()
        if payload.get("organization_id") == "tenant_a"
        and payload.get("attempt_index") == 2
    )
    store.assessment_participants[participant_id] = {
        **attempt_2,
        "session_id": None,
        "launched_at": None,
    }

    before = client.get("/v1/employer/cohorts", headers=admin_headers)
    assert before.status_code == 200
    assert before.json()["cohorts"][0]["stage"] == "scoring"
    assert before.json()["cohorts"][0]["scored"] == 0

    revoked = client.post(
        (
            f"/v1/assessment-runs/{attempt_2['run_id']}/participants/"
            f"{participant_id}/revoke"
        ),
        headers=admin_headers,
        json={"reason": "Second attempt was never launched."},
    )
    assert revoked.status_code == 200, revoked.text

    after = client.get("/v1/employer/cohorts", headers=admin_headers)
    assert after.status_code == 200
    assert after.json()["cohorts"][0]["stage"] == "calibrating"
    assert after.json()["cohorts"][0]["scored"] == 1


def test_mixed_groups_ignore_duplicate_and_out_of_range_attempt_indexes(
    client,
    admin_headers,
) -> None:
    attempt_1_id, attempt_2_id, _ = _seed_two_attempt_assessment_identity(
        score_attempt_2=False
    )
    run_id = next(
        UUID(str(payload.get("id") or key))
        for key, payload in store.assessment_runs.items()
        if payload.get("organization_id") == "tenant_a"
        and payload.get("title") == "Identity regression assessment"
    )
    group_a_id = UUID(
        str(
            next(
                payload["attempt_group_id"]
                for payload in store.assessment_participants.values()
                if payload.get("session_id") == str(attempt_1_id)
            )
        )
    )
    source_session = session_repository.get_session(attempt_1_id)
    assert source_session is not None

    def scored_clone(candidate_id: str):
        clone = source_session.model_copy(
            deep=True,
            update={
                "id": uuid4(),
                "candidate_id": candidate_id,
            },
        )
        session_repository.save_session(clone)
        _score_and_queue(clone.id)
        return clone

    duplicate_a = scored_clone("group_a_duplicate_attempt_1")
    out_of_range_a = scored_clone("group_a_out_of_range_attempt_3")
    for attempt_index, session in (
        (1, duplicate_a),
        (3, out_of_range_a),
    ):
        payload = _participant_payload(
            participant_id=uuid4(),
            tenant_id="tenant_a",
            run_id=run_id,
            task_family_id=source_session.task_family_id,
            attempt_group_id=group_a_id,
            attempt_index=attempt_index,
            label=f"Group A attempt {attempt_index}",
            email=f"group-a-{attempt_index}@example.test",
            session_id=session.id,
        )
        store.assessment_participants[UUID(str(payload["id"]))] = payload

    before_mixed_group = client.get("/v1/employer/cohorts", headers=admin_headers)
    assert before_mixed_group.status_code == 200
    assert before_mixed_group.json()["cohorts"][0]["stage"] == "scoring"
    assert before_mixed_group.json()["cohorts"][0]["scored"] == 0

    group_b_id = uuid4()
    valid_b = scored_clone("group_b_valid_attempt_1")
    valid_b_2 = scored_clone("group_b_valid_attempt_2")
    group_b_payloads = [
        _participant_payload(
            participant_id=uuid4(),
            tenant_id="tenant_a",
            run_id=run_id,
            task_family_id=source_session.task_family_id,
            attempt_group_id=group_b_id,
            attempt_index=1,
            label="Group B valid attempt 1",
            email="group-b-valid@example.test",
            session_id=valid_b.id,
        ),
        _participant_payload(
            participant_id=uuid4(),
            tenant_id="tenant_a",
            run_id=run_id,
            task_family_id=source_session.task_family_id,
            attempt_group_id=group_b_id,
            attempt_index=2,
            label="Group B valid attempt 2",
            email="group-b-valid-2@example.test",
            session_id=valid_b_2.id,
        ),
        _participant_payload(
            participant_id=uuid4(),
            tenant_id="tenant_a",
            run_id=run_id,
            task_family_id=source_session.task_family_id,
            attempt_group_id=group_b_id,
            attempt_index=1,
            label="Group B duplicate attempt 1",
            email="group-b-duplicate@example.test",
            session_id=None,
        ),
        _participant_payload(
            participant_id=uuid4(),
            tenant_id="tenant_a",
            run_id=run_id,
            task_family_id=source_session.task_family_id,
            attempt_group_id=group_b_id,
            attempt_index=3,
            label="Group B out-of-range attempt 3",
            email="group-b-out-of-range@example.test",
            session_id=None,
        ),
    ]
    for payload in group_b_payloads:
        store.assessment_participants[UUID(str(payload["id"]))] = payload

    mixed = client.get("/v1/employer/cohorts", headers=admin_headers)
    assert mixed.status_code == 200
    assert mixed.json()["cohorts"][0]["candidates"] == 2
    assert mixed.json()["cohorts"][0]["stage"] == "scoring"
    assert mixed.json()["cohorts"][0]["scored"] == 1

    _score_and_queue(attempt_2_id)
    completed = client.get("/v1/employer/cohorts", headers=admin_headers)
    assert completed.status_code == 200
    assert completed.json()["cohorts"][0]["stage"] == "calibrating"
    assert completed.json()["cohorts"][0]["scored"] == 2


def test_active_second_attempt_keeps_original_identity_after_source_is_revoked(
    client,
) -> None:
    attempt_1_id, attempt_2_id, _ = _seed_two_attempt_assessment_identity()
    source_key, source_payload = next(
        (key, payload)
        for key, payload in store.assessment_participants.items()
        if payload.get("session_id") == str(attempt_1_id)
    )
    store.assessment_participants[source_key] = {
        **source_payload,
        "revoked_at": datetime.now(timezone.utc).isoformat(),
    }

    identities = participant_identities_by_session("tenant_a")

    assert attempt_1_id not in identities
    assert identities[attempt_2_id].candidate_label == "Stable Assessment Candidate"
    assert identities[attempt_2_id].candidate_email == "stable.identity@example.test"
    assert participant_identity_for_session(session_repository.get_session(attempt_2_id)) == identities[attempt_2_id]
