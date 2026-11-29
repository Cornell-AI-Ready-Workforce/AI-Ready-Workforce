from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from app.core.security import issue_access_token
from app.services.score_publication import job_error_fields
from app.services.assessment_runs_preflight import (
    _inherited_attempt_preflight,
)
from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import (
    case_repository,
    session_repository,
    source_pack_repository,
)
from app.repositories.store import store
from workspace_helpers import complete_workspace_changeset
from helpers import (
    STEPS_LEVELS,
    create_candidate_workspace_family,
    create_frozen_session,
)
from family_unit import attach_unit
from steps_served import serve_steps
from assessment_run_helpers import freeze_run_time
from session_fixture_writes import save_session_in_status


# Mirrors apps/app/app/(candidate)/session/[id]/launch/page.tsx
# NON_ACTIVITY_EVENT_TYPES plus the server-seeded deliverable selection event
# (payload actor_type "system"), which the launch page discriminates by actor.
FRESH_ATTEMPT_BOOTSTRAP_EVENT_TYPES = frozenset(
    {
        "candidate_preflight_acknowledged",
        "preflight_completed",
        "session_started",
        "notice_acknowledged",
        "workspace_deliverable_selection_changed",
    }
)


def test_assessment_job_error_fields_hide_internal_detail() -> None:
    code, detail = job_error_fields(
        {
            "id": "score-job-1",
            "status": "failed_permanent",
            "error_code": "internal_error",
            "error_detail": "candidate jane.private@example.test SQL syntax near secret_table",
            "request_payload": {"request_id": "request-123"},
        }
    )

    assert code == "internal_error"
    assert detail == "Scoring failed. Contact support with request ID: request-123."
    assert "jane.private" not in detail
    assert "secret_table" not in detail


def _launch_candidate_workspace_assessment(
    client,
    admin_headers,
    monkeypatch,
    *,
    email: str,
) -> tuple[str, dict]:
    family = create_candidate_workspace_family()
    created = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Candidate Workspace seed replay",
            "task_family_id": str(family.id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert created.status_code == 201, created.text
    participant = client.post(
        f"/v1/assessment-runs/{created.json()['id']}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Candidate",
            "participant_email": email,
        },
    )
    assert participant.status_code == 201, participant.text
    token = participant.json()["start_url"].split("token=", 1)[1]

    launched = client.post("/v1/assessment-launch", json={"token": token})
    assert launched.status_code == 201, launched.text
    return token, launched.json()


def _two_attempt_candidate_workspace_family():
    family = create_candidate_workspace_family()
    baseline_attempt = family.flow_config.attempts[0]
    baseline_pack = source_pack_repository.get_pack(
        UUID(str(baseline_attempt.source_pack_id))
    )
    assert baseline_pack is not None

    next_pack = baseline_pack.model_copy(
        deep=True,
        update={
            "id": uuid4(),
            "title": "Near-transfer candidate workspace pack",
            "materials": [
                material.model_copy(
                    update={"content": f"Near-transfer: {material.content}"}
                )
                for material in baseline_pack.materials
            ],
            "permissions": {
                **baseline_pack.permissions,
                "source_pack_variant": "near_transfer",
            },
        },
    )
    source_pack_repository.save_pack(next_pack)
    next_variant = family.variants[0].model_copy(
        deep=True,
        update={
            "id": uuid4(),
            "prompt": "Revise the decision artifacts using the near-transfer evidence.",
            "difficulty_level": "attempt_2",
        },
    )
    next_attempt = baseline_attempt.model_copy(
        update={
            "key": "attempt_2",
            "task_variant_id": next_variant.id,
            "pack_variant": "near_transfer",
            "source_pack_id": next_pack.id,
        },
    )
    family = family.model_copy(
        update={
            "variants": [family.variants[0], next_variant],
            "flow_config": family.flow_config.model_copy(
                update={
                    "attempt_mode": "two_attempt",
                    "allow_single_attempt": True,
                    "attempts": [baseline_attempt, next_attempt],
                }
            ),
        }
    )
    case_repository.save_task_family(family)
    return family


def test_attempt_two_inherits_plain_preflight_acknowledgement(client) -> None:
    source = create_frozen_session(candidate_id="preflight_candidate")
    session_repository.append_events(
        source.id,
        [{"event_type": "candidate_preflight_acknowledged", "payload": {}}],
        producer="session_lifecycle",
    )
    assert _inherited_attempt_preflight(
        {"attempt_role": "final_memo", "source_session_id": str(source.id)},
        tenant_id=source.tenant_id,
        candidate_id=source.candidate_id,
        task_family_id=source.task_family_id,
    ) == source.id


@pytest.mark.parametrize("expired", [False, True])
def test_scored_two_attempt_debrief_provisions_sibling_with_task_family(
    client,
    admin_headers,
    monkeypatch,
    expired,
) -> None:
    family = _two_attempt_candidate_workspace_family()
    attach_unit(family.id)
    run = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Two-attempt debrief provisioning",
            "task_family_id": str(family.id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert run.status_code == 201, run.text
    assert run.json()["attempt_keys"] == ["attempt_1", "attempt_2"]

    participant = client.post(
        f"/v1/assessment-runs/{run.json()['id']}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Two Attempt Candidate",
            "participant_email": "two-attempt@example.test",
        },
    )
    assert participant.status_code == 201, participant.text
    assert participant.json()["task_family_id"] == str(family.id)

    token = participant.json()["start_url"].split("token=", 1)[1]
    launch = client.post("/v1/assessment-launch", json={"token": token})
    assert launch.status_code == 201, launch.text
    session_id = UUID(launch.json()["session_id"])

    serve_steps(session_id)
    candidate_token = issue_access_token(
        role="candidate",
        user_id=launch.json()["candidate_id"],
        tenant_id="tenant_a",
    ).access_token
    candidate_headers = {"Authorization": f"Bearer {candidate_token}"}
    acknowledged = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=candidate_headers,
        json={
            "events": [
                {
                    "event_type": "candidate_preflight_acknowledged",
                    "payload": {
                    },
                },
                {
                    "event_type": "preflight_completed",
                    "payload": {"source": "cowork_preflight"},
                },
            ]
        },
    )
    assert acknowledged.status_code == 202, acknowledged.text

    from helpers import submit_self_assessment
    scored_session = session_repository.get_session(session_id)
    save_session_in_status(scored_session.model_copy(update={"status": "scored"}))
    submit_self_assessment(client, session_id, candidate_headers)
    if expired:
        from datetime import timedelta
        from app.core import assessment_runs_common as clock

        first = store.assessment_participants[UUID(participant.json()["id"])]
        deadline = clock._parse_datetime(first["launched_at"]) + timedelta(hours=24)
        freeze_run_time(monkeypatch, lambda: deadline)
    debrief = client.get(
        f"/v1/assessment-sessions/{session_id}/debrief",
        headers=candidate_headers,
    )

    assert debrief.status_code == 200, debrief.text
    assert debrief.json()["overall_score"] == pytest.approx(0.7)
    if expired:
        assert debrief.json()["next_attempt_start_url"] is None
        assert debrief.json()["next_attempt_session_id"] is None
        assert len(list(store.assessment_participants.values())) == 1
        assert store.assessment_participants[UUID(participant.json()["id"])]["revoked_at"] is None
        return
    assert "adaptive_feedback_pair" not in debrief.json()
    assert all(
        "prior_attempt_score" not in section
        for section in debrief.json()["fluency_sections"]
    )
    assert debrief.json()["next_attempt_session_id"] is None
    before_next_launch = client.get(f"/v1/sessions/{session_id}", headers=candidate_headers)
    assert before_next_launch.status_code == 200, before_next_launch.text
    assert before_next_launch.json()["next_attempt_session_id"] is None
    assert debrief.json()["next_attempt_label"] == "Start Task 2"
    assert debrief.json()["next_attempt_start_url"].startswith(
        "/assessment/start?token="
    )
    dashboard = client.get(
        f"/v1/assessment-runs/{run.json()['id']}",
        headers=admin_headers,
    )
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["summary"]["participant_count"] == 1
    assert dashboard.json()["summary"]["attempt_count"] == 2
    assert dashboard.json()["summary"]["launched_count"] == 1
    assert dashboard.json()["summary"]["scored_count"] == 1
    sibling = next(
        item
        for item in dashboard.json()["participants"]
        if item["attempt_index"] == 2
    )
    assert sibling["task_family_id"] == str(family.id)

    next_token = debrief.json()["next_attempt_start_url"].split("token=", 1)[1]
    # D100 requires reflection before the existing reaction gate.
    gated = client.post("/v1/assessment-launch", json={"token": next_token})
    assert gated.status_code == 409, gated.text
    assert "self_reflection_required" in gated.text
    # This fixture scored the session without a candidate submit; the reaction
    # requires the terminal submitted/scored state the real flow reaches.
    from app.schemas.sessions import Session

    source_session = session_repository.get_session(session_id)
    source_payload = source_session.model_dump(mode="json")
    source_payload["instrument_snapshot"] = source_session.instrument_snapshot
    source_payload["status"] = "submitted"
    save_session_in_status(Session.model_validate(source_payload))
    reflection = client.post(
        f"/v1/assessment-sessions/{session_id}/self-reflection",
        headers=candidate_headers,
        json={"did_well": "x" * 100, "improve_next": "y" * 100},
    )
    assert reflection.status_code == 201, reflection.text
    reaction = client.post(
        f"/v1/assessment-sessions/{session_id}/feedback-reaction",
        headers=candidate_headers,
        json={"usefulness": "very"},
    )
    assert reaction.status_code == 201, reaction.text
    next_launch = client.post("/v1/assessment-launch", json={"token": next_token})
    assert next_launch.status_code == 201, next_launch.text
    next_session_id = UUID(next_launch.json()["session_id"])
    for path in (
        f"/v1/sessions/{session_id}",
        f"/v1/assessment-sessions/{session_id}/debrief",
        f"/v1/assessment-sessions/{session_id}/self-reflection",
    ):
        revisited = client.get(path, headers=candidate_headers)
        assert revisited.status_code == 200, revisited.text
        assert revisited.json()["next_attempt_session_id"] == str(next_session_id)
    next_session = client.get(
        f"/v1/sessions/{next_session_id}",
        headers=candidate_headers,
    )
    assert next_session.status_code == 200, next_session.text
    assert next_session.json()["policy"]["preflight_acknowledged"] is True
    assert next_session.json()["policy"]["preflight_inherited_from_attempt_1"] is True
    assert "role_context" not in next_session.json()["policy"]
    inherited_ack = next(
        event
        for event in session_repository.list_events(next_session_id)
        if event["event_type"] == "candidate_preflight_acknowledged"
    )
    assert inherited_ack["payload"]["source_session_id"] == str(session_id)
    fresh_attempt_event_types = {
        event["event_type"]
        for event in session_repository.list_events(next_session_id)
    }
    assert fresh_attempt_event_types <= FRESH_ATTEMPT_BOOTSTRAP_EVENT_TYPES, (
        fresh_attempt_event_types - FRESH_ATTEMPT_BOOTSTRAP_EVENT_TYPES
    )
    # The launch page treats this event type as candidate work unless the seed
    # stamped it; a seed that drops the system actor would resurrect the gate.
    assert all(
        event["payload"].get("actor_type") == "system"
        for event in session_repository.list_events(next_session_id)
        if event["event_type"] == "workspace_deliverable_selection_changed"
    )

    serve_steps(next_session_id)
    scored_session = session_repository.get_session(next_session_id)
    save_session_in_status(scored_session.model_copy(update={"status": "scored"}))
    submit_self_assessment(client, next_session_id, candidate_headers)
    next_debrief = client.get(
        f"/v1/assessment-sessions/{next_session_id}/debrief",
        headers=candidate_headers,
    )
    assert next_debrief.status_code == 200, next_debrief.text
    next_sections = {
        section["key"]: section
        for section in next_debrief.json()["fluency_sections"]
    }
    for key, level in STEPS_LEVELS.items():
        assert next_sections[key]["prior_attempt_score"] == pytest.approx(level / 5)
    assert next_debrief.json()["adaptive_flexibility_v3"]["status"] == "ready"


def test_family_anchored_run_creates_participant_and_session(
    client,
    admin_headers,
) -> None:
    seeded = create_frozen_session()
    created = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Family-anchored assessment",
            "task_family_id": str(seeded.task_family_id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
                "oral_defense_required": True,
            },
        },
    )
    assert created.status_code == 201, created.text
    run = created.json()
    assert run["task_family_id"] == str(seeded.task_family_id)
    assert run["attempt_keys"] == ["attempt_1"]

    participant = client.post(
        f"/v1/assessment-runs/{run['id']}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Candidate",
            "participant_email": "candidate@example.test",
        },
    )
    assert participant.status_code == 201
    token = participant.json()["start_url"].split("token=", 1)[1]

    launched = client.post("/v1/assessment-launch", json={"token": token})

    assert launched.status_code == 201, launched.text
    session = session_repository.get_session(UUID(launched.json()["session_id"]))
    assert session is not None
    assert session.task_family_id == seeded.task_family_id
    assert session.policy["oral_defense_required"] is True
    assert session.policy["assessment_mode"] == "assessment"
    assert session.policy["retention_ttl_days"] == 1095
    assert session.policy["dictation_mode"] == "participant"


@pytest.mark.parametrize("participant_label", ["", "   "])
def test_assessment_participant_rejects_blank_label(
    client,
    admin_headers,
    participant_label: str,
) -> None:
    seeded = create_frozen_session()
    run = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Participant label validation",
            "task_family_id": str(seeded.task_family_id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert run.status_code == 201, run.text

    participant = client.post(
        f"/v1/assessment-runs/{run.json()['id']}/participants",
        headers=admin_headers,
        json={
            "participant_label": participant_label,
            "participant_email": "blank-label@example.test",
        },
    )

    assert participant.status_code == 422


def test_assessment_relaunch_rejects_stale_source_seed_for_ai_draft(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    token, launched = _launch_candidate_workspace_assessment(
        client,
        admin_headers,
        monkeypatch,
        email="stale-seed@example.test",
    )
    action_plan = next(
        artifact
        for artifact in workspace_service.list_artifacts(launched["session_id"])
        if artifact["latest_revision"]["metadata"].get("material_id")
        == "action_plan"
    )
    stored = store.candidate_workspace_artifacts[action_plan["artifact_id"]]
    store.candidate_workspace_artifacts[action_plan["artifact_id"]] = {
        **stored,
        "status": "source",
    }

    replayed = client.post("/v1/assessment-launch", json={"token": token})

    assert replayed.status_code == 409
    assert replayed.json()["detail"] == (
        "Assessment workspace seed failed: "
        "source_pack_workspace_stale_seed:action_plan"
    )


@pytest.mark.parametrize("after_seed", [False, True])
def test_assessment_launch_rejects_broken_source_lineage_and_voids_failed_session(
    client,
    admin_headers,
    monkeypatch,
    after_seed,
) -> None:
    family = create_candidate_workspace_family()
    created = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Broken source lineage",
            "task_family_id": str(family.id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert created.status_code == 201, created.text
    participant = client.post(
        f"/v1/assessment-runs/{created.json()['id']}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Candidate",
            "participant_email": "broken-lineage@example.test",
        },
    )
    assert participant.status_code == 201, participant.text
    token = participant.json()["start_url"].split("token=", 1)[1]
    session_ids_before = {
        session.id for session in session_repository.list_sessions("tenant_a")
    }

    def list_artifacts_with_broken_lineage(_session_id: str) -> list[dict]:
        return [
            {
                "artifact_id": "artifact-broken-lineage",
                "latest_revision": {
                    "revision_number": 2,
                    "parent_revision_id": "revision-missing",
                },
            }
        ]

    if after_seed:
        from app.services import assessment_runs as ar
        from app.services.source_pack_workspace import SourcePackWorkspaceSeedError
        original_seed = ar.seed_generated_source_pack_workspace
        def fail_after_seed(*args, **kwargs):
            original_seed(*args, **kwargs)
            raise SourcePackWorkspaceSeedError('source_pack_workspace_lineage_broken:artifact-broken-lineage')
        monkeypatch.setattr(ar, 'seed_generated_source_pack_workspace', fail_after_seed)
    else:
        monkeypatch.setattr(workspace_service, 'list_artifacts', list_artifacts_with_broken_lineage)

    launched = client.post("/v1/assessment-launch", json={"token": token})

    assert launched.status_code == 409
    assert launched.json()["detail"] == (
        "Assessment workspace seed failed: "
        "source_pack_workspace_lineage_broken:artifact-broken-lineage"
    )
    sessions = session_repository.list_sessions("tenant_a")
    assert {session.id for session in sessions if session.status != "void"} == session_ids_before
    failed = [session for session in sessions if session.id not in session_ids_before]
    assert len(failed) == 1
    assert failed[0].status == "void"
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.events import EventLogModel
    from app.models.assessments import AssessmentParticipantModel
    with SessionLocal() as db:
        evidence = list(db.scalars(select(EventLogModel).where(EventLogModel.session_id == str(failed[0].id))))
        assert bool(evidence) is after_seed  # Committed evidence needs its session FK parent.
        assert db.get(AssessmentParticipantModel, participant.json()['id']).session_id is None


def test_assessment_relaunch_ignores_promoted_artifact_with_seeded_title(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    token, launched = _launch_candidate_workspace_assessment(
        client,
        admin_headers,
        monkeypatch,
        email="promoted-title-shadow@example.test",
    )
    session_id = launched["session_id"]
    seeded_source = next(
        artifact
        for artifact in workspace_service.list_artifacts(session_id)
        if artifact["latest_revision"]["metadata"].get("material_id")
        == "source_evidence"
    )
    staged = workspace_service.create_staged_output(
        session_id=session_id,
        output_type="md",
        content="Candidate-promoted working copy.",
        created_by_actor="ai_assistant",
    )
    changeset = complete_workspace_changeset(
        session_id=session_id,
        summary="Promote a working copy",
        rationale="Keep a candidate-owned version of the source notes.",
        operations=[
            {
                "operation_type": "promote_staged_output",
                "target_artifact_id": None,
                "target_artifact_type": "md",
                "base_revision_id": None,
                "operation_payload": {
                    "staged_output_id": staged["staged_output_id"],
                    "artifact_type": "md",
                    "title": seeded_source["title"],
                },
                "before_preview": "",
                "after_preview": "Candidate-promoted working copy.",
                "summary": "Promote source working copy",
            }
        ],
    )
    applied = changeset
    assert applied["status"] == "applied"

    replayed = client.post("/v1/assessment-launch", json={"token": token})

    assert replayed.status_code == 200, replayed.text


def test_assessment_relaunch_keeps_matching_workspace_seed_idempotent(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    token, launched = _launch_candidate_workspace_assessment(
        client,
        admin_headers,
        monkeypatch,
        email="matching-seed@example.test",
    )
    before_ids = {
        artifact["artifact_id"]
        for artifact in workspace_service.list_artifacts(launched["session_id"])
    }

    replayed = client.post("/v1/assessment-launch", json={"token": token})

    assert replayed.status_code == 200, replayed.text
    after_ids = {
        artifact["artifact_id"]
        for artifact in workspace_service.list_artifacts(launched["session_id"])
    }
    assert after_ids == before_ids


def test_run_rejects_attempt_key_outside_family_flow(
    client,
    admin_headers,
) -> None:
    seeded = create_frozen_session()
    response = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Invalid attempt selection",
            "task_family_id": str(seeded.task_family_id),
            "attempt_keys": ["not_declared"],
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert response.status_code == 400
    assert response.json()["detail"] == (
        "attempt_keys must use the family's declared protocol or its "
        "permitted first-attempt-only subset."
    )
