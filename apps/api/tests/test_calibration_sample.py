from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from app.services.calibration_sample import evaluate_calibration_sample


TASK_FAMILY_ID = UUID("10000000-0000-0000-0000-000000000001")


class FilteredRows(dict):
    def values_where(self, **filters):
        return [
            row for row in self.values()
            if all(
                (row.get("organization_id") or row.get("tenant_id")) == value
                if key == "organization_id" else row.get(key) == value
                for key, value in filters.items()
            )
        ]


@dataclass
class FakeCalibrationStore:
    assessment_runs: dict[str, dict] = field(default_factory=FilteredRows)
    assessment_participants: dict[str, dict] = field(default_factory=FilteredRows)
    calibration_scores: dict[str, dict] = field(default_factory=FilteredRows)
    calibration_adjudications: dict[str, dict] = field(default_factory=FilteredRows)
    scores: dict[str, dict] = field(default_factory=dict)
    reports: dict[str, dict] = field(default_factory=dict)
    sessions: dict[str, dict] = field(default_factory=dict)


def _add_assessment_session(
    store: FakeCalibrationStore,
    *,
    session_id: str,
    participant_id: str,
    run_id: str = "run_1",
    tenant_id: str = "org_aiw-demo",
) -> None:
    store.assessment_runs.setdefault(
        run_id,
        {
            "id": run_id,
            "tenant_id": tenant_id,
            "task_family_id": str(TASK_FAMILY_ID),
        },
    )
    store.assessment_participants[participant_id] = {
        "id": participant_id,
        "tenant_id": tenant_id,
        "run_id": run_id,
        "session_id": session_id,
    }
    store.sessions[session_id] = {
        "id": session_id,
        "tenant_id": tenant_id,
        "status": "submitted",
    }
    store.reports[session_id] = {"session_id": session_id, "tenant_id": tenant_id}


def _add_calibration_score(
    store: FakeCalibrationStore,
    *,
    session_id: str,
    reviewer_id: str,
    tenant_id: str = "org_aiw-demo",
    dimension_scores: list[dict] | None = None,
    review_mode: str = "blind_calibration",
) -> None:
    key = f"{session_id}:{reviewer_id}"
    store.calibration_scores[key] = {
        "review_id": f"review:{session_id}:{reviewer_id}",
        "tenant_id": tenant_id,
        "session_id": session_id,
        "reviewer_id": reviewer_id,
        "review_mode": review_mode,
        "blindness_receipt": (
            {
                "receipt_id": f"receipt:{session_id}:{reviewer_id}",
                "policy_version": "1.0",
                "instrument_hash": f"instrument:{session_id}",
                "rubric_version": "rubric-v1",
                "candidate_identity_hidden": True,
                "model_score_hidden": True,
                "cohort_context_hidden": True,
                "other_raters_hidden": True,
                "telemetry_hidden": True,
                "rubric_started_unrated": True,
            }
            if review_mode == "blind_calibration"
            else None
        ),
        "composite_score": 4.0,
        "dimension_scores": dimension_scores
        if dimension_scores is not None
        else [{"name": "Task framing", "weight": 100, "score": 4}],
    }


def _add_adjudication(
    store: FakeCalibrationStore,
    *,
    session_id: str,
    tenant_id: str = "org_aiw-demo",
) -> None:
    rating_artifacts = [
        payload
        for payload in store.calibration_scores.values()
        if payload.get("tenant_id") == tenant_id
        and payload.get("session_id") == session_id
        and payload.get("review_mode") == "blind_calibration"
    ]
    store.calibration_adjudications[session_id] = {
        "id": f"adjudication:{session_id}",
        "tenant_id": tenant_id,
        "session_id": session_id,
        "classification": "no_material_disagreement",
        "adjudicator_note": "The independent ratings were reviewed against the frozen anchors.",
        "dimension_scores": [{"name": "Task framing", "weight": 100, "score": 4}],
        "blind_review_ids": [payload["review_id"] for payload in rating_artifacts],
        "instrument_hash": f"instrument:{session_id}",
        "rubric_version": "rubric-v1",
        "model_id": "model-v1",
    }


def test_calibration_sample_returns_collection_actions_for_missing_sessions_and_raters():
    store = FakeCalibrationStore()
    _add_assessment_session(store, session_id="session_ready", participant_id="participant_ready")
    _add_assessment_session(store, session_id="session_one_rater", participant_id="participant_one_rater")
    _add_assessment_session(store, session_id="session_unrated", participant_id="participant_unrated")
    _add_calibration_score(store, session_id="session_ready", reviewer_id="rater_1")
    _add_calibration_score(store, session_id="session_ready", reviewer_id="rater_2")
    _add_calibration_score(store, session_id="session_one_rater", reviewer_id="rater_1")

    status = evaluate_calibration_sample(
        store,
        tenant_id="org_aiw-demo",
        min_sessions=4,
        min_raters_per_session=2,
    )

    assert status.ok is False
    assert status.reason == "insufficient_scored_assessment_sessions"
    assert status.remaining_scored_assessment_sessions == 1
    assert status.remaining_rater_assignments == 5
    assert status.ignored_rating_artifact_count == 0
    assert [action.kind for action in status.collection_actions] == [
        "collect_scored_assessment_sessions",
        "complete_adjudication",
        "add_human_ratings",
        "add_human_ratings",
    ]
    collect_action = status.collection_actions[0]
    assert collect_action.count == 1
    assert collect_action.route == "/assessments"
    assert "Create and score 1 more assessment session" in collect_action.label
    assert collect_action.assignment_hint == "Score the new assessment session before assigning human raters."

    adjudication_action = status.collection_actions[1]
    assert adjudication_action.session_id == "session_ready"
    assert adjudication_action.route == "/review-queue/session_ready?mode=adjudication"

    one_rater_action = status.collection_actions[2]
    assert one_rater_action.session_id == "session_one_rater"
    assert one_rater_action.participant_id == "participant_one_rater"
    assert one_rater_action.count == 1
    assert one_rater_action.reviewer_count == 1
    assert one_rater_action.required_reviewer_count == 2
    assert one_rater_action.reviewer_ids == ["rater_1"]
    assert one_rater_action.route == "/review-queue/session_one_rater?mode=blind"
    assert one_rater_action.assignment_hint == "Assign a reviewer who has not rated this session; already rated by rater_1."

    unrated_action = status.collection_actions[3]
    assert unrated_action.session_id == "session_unrated"
    assert unrated_action.count == 2
    assert unrated_action.route == "/review-queue/session_unrated?mode=blind"
    assert unrated_action.assignment_hint == "Assign 2 independent reviewers."


def test_calibration_sample_ignores_malformed_rating_artifacts():
    store = FakeCalibrationStore()
    _add_assessment_session(store, session_id="session_incomplete", participant_id="participant_incomplete")
    _add_calibration_score(store, session_id="session_incomplete", reviewer_id="rater_valid")
    store.calibration_scores["session_incomplete:rater_empty"] = {
        "tenant_id": "org_aiw-demo",
        "session_id": "session_incomplete",
        "reviewer_id": "rater_empty",
        "composite_score": 4.0,
        "dimension_scores": [],
    }
    store.calibration_scores["session_incomplete:rater_bad_composite"] = {
        "tenant_id": "org_aiw-demo",
        "session_id": "session_incomplete",
        "reviewer_id": "rater_bad_composite",
        "composite_score": 0.0,
        "dimension_scores": [{"name": "Task framing", "weight": 100, "score": 4}],
    }

    status = evaluate_calibration_sample(
        store,
        tenant_id="org_aiw-demo",
        min_sessions=1,
        min_raters_per_session=2,
    )

    assert status.ok is False
    assert status.reason == "insufficient_blind_human_rater_coverage"
    assert status.sessions_with_required_raters == 0
    assert status.remaining_rater_assignments == 1
    assert status.ignored_rating_artifact_count == 2
    assert status.incomplete_sessions[0].reviewer_count == 1
    assert status.incomplete_sessions[0].reviewer_ids == ["rater_valid"]
    assert status.collection_actions[0].route == "/review-queue/session_incomplete?mode=blind"
    assert status.collection_actions[0].count == 1
    assert status.collection_actions[0].assignment_hint == (
        "Assign a reviewer who has not rated this session; already rated by rater_valid."
    )


def test_calibration_sample_ready_status_has_no_collection_actions():
    store = FakeCalibrationStore()
    _add_assessment_session(store, session_id="session_a", participant_id="participant_a")
    _add_assessment_session(store, session_id="session_b", participant_id="participant_b")
    _add_calibration_score(store, session_id="session_a", reviewer_id="rater_1")
    _add_calibration_score(store, session_id="session_a", reviewer_id="rater_2")
    _add_calibration_score(store, session_id="session_b", reviewer_id="rater_1")
    _add_calibration_score(store, session_id="session_b", reviewer_id="rater_3")

    awaiting_adjudication = evaluate_calibration_sample(
        store,
        tenant_id="org_aiw-demo",
        min_sessions=2,
        min_raters_per_session=2,
    )

    assert awaiting_adjudication.ok is False
    assert awaiting_adjudication.reason == "missing_calibration_adjudication"
    assert [action.kind for action in awaiting_adjudication.collection_actions] == [
        "complete_adjudication",
        "complete_adjudication",
    ]
    assert awaiting_adjudication.session_statuses[0].blindness_complete is True
    assert awaiting_adjudication.session_statuses[0].anchor_qualification_complete is True
    assert awaiting_adjudication.session_statuses[0].agreement_observed is True
    assert awaiting_adjudication.session_statuses[0].adjudication_complete is False
    assert [row.reviewer_id for row in awaiting_adjudication.session_statuses[0].rater_scores] == [
        "rater_1",
        "rater_2",
    ]
    assert awaiting_adjudication.session_statuses[0].pooled_median == 4.0

    _add_adjudication(store, session_id="session_a")
    _add_adjudication(store, session_id="session_b")
    status = evaluate_calibration_sample(
        store,
        tenant_id="org_aiw-demo",
        min_sessions=2,
        min_raters_per_session=2,
    )

    assert status.ok is True
    assert status.reason == "calibration_sample_ready"
    assert status.ignored_rating_artifact_count == 0
    assert [item.session_id for item in status.session_statuses] == [
        "session_a",
        "session_b",
    ]
    assert [item.reviewer_count for item in status.session_statuses] == [2, 2]
    assert [item.inter_rater_agreement for item in status.session_statuses] == [1.0, 1.0]
    assert status.collection_actions == []


def test_calibration_sample_rejects_adjudication_without_matching_lineage():
    store = FakeCalibrationStore()
    _add_assessment_session(store, session_id="session_a", participant_id="participant_a")
    _add_calibration_score(store, session_id="session_a", reviewer_id="rater_1")
    _add_calibration_score(store, session_id="session_a", reviewer_id="rater_2")
    _add_adjudication(store, session_id="session_a")
    store.calibration_adjudications["session_a"]["instrument_hash"] = "different-packet"

    status = evaluate_calibration_sample(
        store,
        tenant_id="org_aiw-demo",
        min_sessions=1,
        min_raters_per_session=2,
    )

    assert status.ok is False
    assert status.reason == "missing_calibration_adjudication"
    assert status.session_statuses[0].adjudication_complete is False
    assert status.collection_actions[0].kind == "complete_adjudication"


def test_calibration_sample_excludes_void_and_revoked_sessions() -> None:
    store = FakeCalibrationStore()
    for suffix in ("reportable", "void", "revoked"):
        session_id = f"session_{suffix}"
        _add_assessment_session(
            store,
            session_id=session_id,
            participant_id=f"participant_{suffix}",
        )
        _add_calibration_score(
            store,
            session_id=session_id,
            reviewer_id="rater_1",
        )
        _add_calibration_score(
            store,
            session_id=session_id,
            reviewer_id="rater_2",
        )
    store.sessions["session_void"]["status"] = "void"
    store.assessment_participants["participant_revoked"]["revoked_at"] = (
        "2026-07-23T12:00:00+00:00"
    )

    status = evaluate_calibration_sample(
        store,
        tenant_id="org_aiw-demo",
        min_sessions=3,
        min_raters_per_session=2,
    )

    assert status.ok is False
    assert status.reason == "insufficient_scored_assessment_sessions"
    assert status.scored_assessment_session_count == 1
    assert status.sessions_with_required_raters == 1
    assert status.ready_session_ids == []
    assert status.remaining_scored_assessment_sessions == 2
    assert [action.kind for action in status.collection_actions] == [
        "collect_scored_assessment_sessions",
        "complete_adjudication",
    ]


def test_calibration_sample_status_reports_human_model_count_metadata():
    store = FakeCalibrationStore()
    _add_assessment_session(store, session_id="session_a", participant_id="participant_a")
    dimensions = [
        {"name": "task_framing", "weight": 50, "score": 4},
        {"name": "communication", "weight": 50, "score": 4},
    ]
    _add_calibration_score(
        store,
        session_id="session_a",
        reviewer_id="rater_1",
        dimension_scores=dimensions,
    )
    _add_calibration_score(
        store,
        session_id="session_a",
        reviewer_id="rater_2",
        dimension_scores=dimensions,
    )
    store.reports["session_a"] = {
        "session_id": "session_a",
        "tenant_id": "org_aiw-demo",
        "score_result": {"scoring_protocol": "steps_v1", "dimension_scores": {"task_framing": 0.8, "communication": 0.73}},
    }

    status = evaluate_calibration_sample(
        store,
        tenant_id="org_aiw-demo",
        min_sessions=1,
        min_raters_per_session=2,
    )

    session_status = status.session_statuses[0]
    assert session_status.human_vs_model_agreement == 1.0
    assert session_status.hvm_compared_dimensions == 1
    assert session_status.hvm_excluded_dimensions == 1
