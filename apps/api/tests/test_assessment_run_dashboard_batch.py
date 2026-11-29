from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from app.schemas.jobs import JobStatus
from app.schemas.sessions import Session
from app.services import assessment_runs
from assessment_run_helpers import freeze_run_time


RUN_ID = UUID("10000000-0000-0000-0000-000000000001")
FAMILY_ID = UUID("20000000-0000-0000-0000-000000000001")
CONTROL_SESSION_ID = UUID("30000000-0000-0000-0000-000000000001")
TREATMENT_SESSION_ID = UUID("30000000-0000-0000-0000-000000000002")
FAILED_JOB_ID = UUID("40000000-0000-0000-0000-000000000001")


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(timezone.utc)


def _stub_dashboard_sources(monkeypatch) -> None:
    freeze_run_time(monkeypatch, lambda: _dt("2026-09-01T12:10:00+00:00"))
    run_payload = {
        "id": str(RUN_ID),
        "organization_id": "tenant_a",
        "task_family_id": str(FAMILY_ID),
        "attempt_keys": ["attempt_1"],
        "policy": {
            "oral_defense_required": False,
            "pilot_findings": None,
            "feedback_condition": "ai_feedback",
            "condition_assignment": "randomized",
        },
        "title": "Three participant golden run",
        "status": "active",
        "panel_study": False,
        "created_by": "admin_1",
        "created_at": _dt("2026-09-01T12:00:00+00:00"),
        "updated_at": _dt("2026-09-01T12:05:00+00:00"),
    }
    participants = [
        {
            "id": "50000000-0000-0000-0000-000000000001",
            "organization_id": "tenant_a",
            "run_id": str(RUN_ID),
            "task_family_id": str(FAMILY_ID),
            "is_preview": False,
            "session_id": None,
            "participant_label": "Unlaunched",
            "participant_email": "unlaunched@example.test",
            "launch_metadata": {},
            "launch_expires_at": _dt("2026-09-16T12:00:00+00:00"),
            "created_at": _dt("2026-09-01T12:01:00+00:00"),
            "updated_at": _dt("2026-09-01T12:01:00+00:00"),
        },
        {
            "id": "50000000-0000-0000-0000-000000000002",
            "organization_id": "tenant_a",
            "run_id": str(RUN_ID),
            "task_family_id": str(FAMILY_ID),
            "is_preview": False,
            "session_id": str(CONTROL_SESSION_ID),
            "participant_label": "Control",
            "participant_email": "control@example.test",
            "launch_metadata": {},
            "launch_expires_at": _dt("2026-09-16T12:00:00+00:00"),
            "launched_at": _dt("2026-09-01T12:03:00+00:00"),
            "created_at": _dt("2026-09-01T12:02:00+00:00"),
            "updated_at": _dt("2026-09-01T12:03:00+00:00"),
        },
        {
            "id": "50000000-0000-0000-0000-000000000003",
            "organization_id": "tenant_a",
            "run_id": str(RUN_ID),
            "task_family_id": str(FAMILY_ID),
            "is_preview": False,
            "session_id": str(TREATMENT_SESSION_ID),
            "participant_label": "Treatment",
            "participant_email": "treatment@example.test",
            "launch_metadata": {},
            "launch_expires_at": _dt("2026-09-16T12:00:00+00:00"),
            "score_job_id": str(FAILED_JOB_ID),
            "launched_at": _dt("2026-09-01T12:05:00+00:00"),
            "created_at": _dt("2026-09-01T12:04:00+00:00"),
            "updated_at": _dt("2026-09-01T12:06:00+00:00"),
        },
    ]
    sessions = {
        CONTROL_SESSION_ID: Session(
            id=CONTROL_SESSION_ID,
            tenant_id="tenant_a",
            task_family_id=FAMILY_ID,
            candidate_id="control-candidate",
            status="active",
            policy={"feedback_condition": "self_reflection"},
            created_at=_dt("2026-09-01T12:03:00+00:00"),
            updated_at=_dt("2026-09-01T12:03:00+00:00"),
        ),
        TREATMENT_SESSION_ID: Session(
            id=TREATMENT_SESSION_ID,
            tenant_id="tenant_a",
            task_family_id=FAMILY_ID,
            candidate_id="treatment-candidate",
            status="submitted",
            policy={"feedback_condition": "ai_feedback"},
            created_at=_dt("2026-09-01T12:05:00+00:00"),
            updated_at=_dt("2026-09-01T12:07:00+00:00"),
        ),
    }
    events = {
        CONTROL_SESSION_ID: [
            {"event_type": "candidate_preflight_acknowledged", "created_at": "2026-09-01T12:03:30+00:00"},
            {"event_type": "session_started", "created_at": "2026-09-01T12:04:00+00:00"},
        ],
        TREATMENT_SESSION_ID: [
            {"event_type": "session_submitted", "created_at": "2026-09-01T12:07:00+00:00"},
        ],
    }

    monkeypatch.setattr(assessment_runs, "_get_run_payload", lambda *a, **k: run_payload)
    monkeypatch.setattr(assessment_runs, "_participant_payloads", lambda *a, **k: participants)
    monkeypatch.setattr(
        assessment_runs,
        "list_assessment_email_deliveries_by_participant_ids",
        lambda **kwargs: {},
    )
    monkeypatch.setattr(
        assessment_runs.session_repository,
        "get_session",
        lambda session_id: sessions.get(session_id),
    )
    monkeypatch.setattr(
        assessment_runs.session_repository,
        "get_sessions",
        lambda session_ids: [sessions[session_id] for session_id in session_ids],
        raising=False,
    )
    monkeypatch.setattr(
        assessment_runs.session_repository,
        "list_events",
        lambda session_id: events[session_id],
    )
    monkeypatch.setattr(assessment_runs.scoring_repository, "get_report", lambda session_id: None)

    monkeypatch.setattr(
        assessment_runs,
        "_latest_score_job_for_session",
        lambda **kwargs: (
            {
                "id": str(FAILED_JOB_ID),
                "status": "failed_permanent",
                "error_code": "evaluator_schema_invalid",
                "request_payload": {"request_id": "golden-score-request"},
            }
            if kwargs["session_id"] == TREATMENT_SESSION_ID
            else None
        ),
    )

    def latest_job(tenant_id, *, target_type, target_id, job_type=None):
        if target_id != str(TREATMENT_SESSION_ID):
            return None
        return JobStatus(
            job_id=FAILED_JOB_ID,
            status="failed_permanent",
            job_type="score",
            target_type="session",
            target_id=target_id,
            error_code="evaluator_schema_invalid",
            last_error_code="evaluator_schema_invalid",
            last_error_detail="sanitized evaluator failure",
            request_id="golden-score-request",
            submitted_at=_dt("2026-09-01T12:07:00+00:00"),
            attempt_count=3,
            max_attempts=3,
        )

    monkeypatch.setattr(assessment_runs, "get_latest_job_for_target", latest_job)
    monkeypatch.setattr(assessment_runs, "_dashboard_runtime", lambda participants, tenant_id: {
        str(sid): {
            "events": events[sid], "report": None,
            "score_job": assessment_runs._latest_score_job_for_session(session_id=sid),
            "failed_score_job_id": str(FAILED_JOB_ID) if sid == TREATMENT_SESSION_ID else None,
        }
        for sid in sessions
    })


def test_assessment_run_dashboard_payload_golden_with_failed_job_field(
    monkeypatch,
) -> None:
    _stub_dashboard_sources(monkeypatch)

    dashboard = assessment_runs.get_assessment_dashboard(
        run_id=RUN_ID,
        tenant_id="tenant_a",
    )

    assert dashboard.model_dump(mode="json") == {
        "run": {
            "id": str(RUN_ID),
            "tenant_id": "tenant_a",
            "task_family_id": str(FAMILY_ID),
            "attempt_keys": ["attempt_1"],
            "policy": {
                "oral_defense_required": False,
                "pilot_findings": None,
                "feedback_condition": "ai_feedback",
                "condition_assignment": "randomized",
                "improvement_bonus": True,
            },
            "title": "Three participant golden run",
            "status": "active",
            "panel_study": False,
            "created_by": "admin_1",
            "created_at": "2026-09-01T12:00:00Z",
            "updated_at": "2026-09-01T12:05:00Z",
        },
        "summary": {
            "participant_count": 3,
            "attempt_count": 3,
            "launch_ready_count": 1,
            "launch_expired_count": 0,
            "launch_blocked_count": 0,
            "launched_count": 2,
            "preflight_acknowledged_count": 1,
            "submitted_count": 1,
            "scored_count": 0,
            "errored_count": 1,
            "average_event_coverage": 0.214,
            "expected_event_groups": [
                "preflight_acknowledged",
                "session_started",
                "data_check",
                "dashboard_action",
                "copilot_invoked",
                "assistant_interaction",
                "session_submitted",
            ],
        },
        "participants": [
            {
                "id": "50000000-0000-0000-0000-000000000001",
                "tenant_id": "tenant_a",
                "run_id": str(RUN_ID),
                "task_family_id": str(FAMILY_ID),
                "is_preview": False,
                "session_id": None,
                "participant_label": "Unlaunched",
                "participant_email": "unlaunched@example.test",
                "status": "not_launched",
                "launch_status": "ready",
                "launch_error_code": None,
                "launch_error_detail": None,
                "start_url": None,
                "internal_report_path": None,
                "private_debrief_path": None,
                "score_job_id": None,
                "failed_score_job_id": None,
                "attempt_group_id": None,
                "attempt_index": None,
                "attempt_role": "single",
                "source_session_id": None,
                "source_pack_variant": None,
                "feedback_condition": None,
                "launch_metadata": {},
                "launch_expires_at": "2026-09-16T12:00:00Z",
                "launched_at": None,
                "preflight_acknowledged_at": None,
                "submitted_at": None,
                "scored_at": None,
                "debrief_viewed_at": None,
                "revoked_at": None,
                "revoke_reason": None,
                "overall_score": None,
                "needs_human_review": None,
                "score_status": None,
                "event_coverage": None,
                "missing_event_groups": [],
                "last_error_code": None,
                "last_error_detail": None,
                "email_deliveries": [],
                "created_at": "2026-09-01T12:01:00Z",
                "updated_at": "2026-09-01T12:01:00Z",
            },
            {
                "id": "50000000-0000-0000-0000-000000000002",
                "tenant_id": "tenant_a",
                "run_id": str(RUN_ID),
                "task_family_id": str(FAMILY_ID),
                "is_preview": False,
                "session_id": str(CONTROL_SESSION_ID),
                "participant_label": "Control",
                "participant_email": "control@example.test",
                "status": "active",
                "launch_status": "launched",
                "launch_error_code": None,
                "launch_error_detail": None,
                "start_url": None,
                "internal_report_path": f"/reports/{CONTROL_SESSION_ID}",
                "private_debrief_path": f"/session/{CONTROL_SESSION_ID}/feedback",
                "score_job_id": None,
                "failed_score_job_id": None,
                "attempt_group_id": None,
                "attempt_index": None,
                "attempt_role": "single",
                "source_session_id": None,
                "source_pack_variant": None,
                "feedback_condition": "self_reflection",
                "launch_metadata": {},
                "launch_expires_at": "2026-09-16T12:00:00Z",
                "launched_at": "2026-09-01T12:03:00Z",
                "preflight_acknowledged_at": "2026-09-01T12:03:30Z",
                "submitted_at": None,
                "scored_at": None,
                "debrief_viewed_at": None,
                "revoked_at": None,
                "revoke_reason": None,
                "overall_score": None,
                "needs_human_review": None,
                "score_status": None,
                "event_coverage": 0.286,
                "missing_event_groups": [
                    "data_check",
                    "dashboard_action",
                    "copilot_invoked",
                    "assistant_interaction",
                    "session_submitted",
                ],
                "last_error_code": None,
                "last_error_detail": None,
                "email_deliveries": [],
                "created_at": "2026-09-01T12:02:00Z",
                "updated_at": "2026-09-01T12:03:00Z",
            },
            {
                "id": "50000000-0000-0000-0000-000000000003",
                "tenant_id": "tenant_a",
                "run_id": str(RUN_ID),
                "task_family_id": str(FAMILY_ID),
                "is_preview": False,
                "session_id": str(TREATMENT_SESSION_ID),
                "participant_label": "Treatment",
                "participant_email": "treatment@example.test",
                "status": "submitted",
                "launch_status": "launched",
                "launch_error_code": None,
                "launch_error_detail": None,
                "start_url": None,
                "internal_report_path": f"/reports/{TREATMENT_SESSION_ID}",
                "private_debrief_path": f"/session/{TREATMENT_SESSION_ID}/feedback",
                "score_job_id": str(FAILED_JOB_ID),
                "failed_score_job_id": str(FAILED_JOB_ID),
                "attempt_group_id": None,
                "attempt_index": None,
                "attempt_role": "single",
                "source_session_id": None,
                "source_pack_variant": None,
                "feedback_condition": "ai_feedback",
                "launch_metadata": {},
                "launch_expires_at": "2026-09-16T12:00:00Z",
                "launched_at": "2026-09-01T12:05:00Z",
                "preflight_acknowledged_at": None,
                "submitted_at": "2026-09-01T12:07:00Z",
                "scored_at": None,
                "debrief_viewed_at": None,
                "revoked_at": None,
                "revoke_reason": None,
                "overall_score": None,
                "needs_human_review": None,
                "score_status": None,
                "event_coverage": 0.143,
                "missing_event_groups": [
                    "preflight_acknowledged",
                    "session_started",
                    "data_check",
                    "dashboard_action",
                    "copilot_invoked",
                    "assistant_interaction",
                ],
                "last_error_code": "evaluator_schema_invalid",
                "last_error_detail": "Scoring failed. Contact support with request ID: golden-score-request.",
                "email_deliveries": [],
                "created_at": "2026-09-01T12:04:00Z",
                "updated_at": "2026-09-01T12:06:00Z",
            },
        ],
    }


def test_assessment_run_dashboard_batch_loads_sessions(monkeypatch) -> None:
    _stub_dashboard_sources(monkeypatch)
    batch_calls: list[set[UUID]] = []
    original_get_sessions = assessment_runs.session_repository.get_sessions

    def get_sessions(session_ids):
        batch_calls.append(set(session_ids))
        return original_get_sessions(session_ids)

    monkeypatch.setattr(assessment_runs.session_repository, "get_sessions", get_sessions)
    monkeypatch.setattr(
        assessment_runs.session_repository,
        "get_session",
        lambda session_id: (_ for _ in ()).throw(AssertionError("single session query")),
    )

    assessment_runs.get_assessment_dashboard(run_id=RUN_ID, tenant_id="tenant_a")

    assert batch_calls == [{CONTROL_SESSION_ID, TREATMENT_SESSION_ID}]
