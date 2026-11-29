from __future__ import annotations

from collections import defaultdict
from math import isfinite
from statistics import median
from types import SimpleNamespace
from typing import Any, Literal
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select

from app.models.assessments import (
    AssessmentParticipantModel,
)
from app.models.entities import (
    CalibrationAdjudicationModel,
    CalibrationScoreModel,
    ReportModel,
    ScoreResultModel,
)
from app.models.sessions import (
    SessionModel,
)
from app.repositories.sql_store import SQLStore
from app.schemas.contracts import (
    AssessmentCalibrationCollectionAction,
    AssessmentCalibrationRaterScore,
    AssessmentCalibrationSampleStatus,
    AssessmentCalibrationSessionStatus,
    ReviewerDimensionScore,
)
from app.schemas.score_protocols import SCORING_PROTOCOL_RETIRED
from app.services.calibration_model_scores import model_dimension_scores
from app.services.reviewer_agreement import human_vs_model_agreement, inter_rater_agreement


DEFAULT_MIN_SESSIONS = 8
DEFAULT_MIN_RATERS_PER_SESSION = 2


def _tenant_id(payload: dict[str, Any]) -> str | None:
    value = payload.get("tenant_id") or payload.get("organization_id")
    return str(value) if value else None


def _string_id(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _key_candidates(key: str) -> tuple[str, UUID] | tuple[str]:
    try:
        return (key, UUID(key))
    except ValueError:
        return (key,)


def _store_get(mapping: Any, key: str) -> dict[str, Any] | None:
    getter = getattr(mapping, "get", None)
    if getter is None:
        return None
    for candidate in _key_candidates(key):
        try:
            payload = getter(candidate)
        except (KeyError, TypeError, ValueError):
            continue
        if payload is not None:
            return payload
    return None


def _valid_human_rating_artifact(payload: dict[str, Any]) -> bool:
    if payload.get("review_mode") != "blind_calibration":
        return False
    receipt = payload.get("blindness_receipt")
    if not isinstance(receipt, dict):
        return False
    if (
        receipt.get("policy_version") != "1.0"
        or not _string_id(receipt.get("receipt_id"))
        or not _string_id(receipt.get("instrument_hash"))
        or not _string_id(receipt.get("rubric_version"))
        or any(
            receipt.get(key) is not True
            for key in (
                "candidate_identity_hidden",
                "model_score_hidden",
                "cohort_context_hidden",
                "other_raters_hidden",
                "telemetry_hidden",
                "rubric_started_unrated",
            )
        )
    ):
        return False
    raw_composite_score = payload.get("composite_score")
    if not isinstance(raw_composite_score, (int, float)):
        return False
    composite_score = float(raw_composite_score)
    if not isfinite(composite_score) or composite_score < 1 or composite_score > 5:
        return False

    dimension_scores = payload.get("dimension_scores")
    if not isinstance(dimension_scores, list) or not dimension_scores:
        return False
    try:
        parsed_scores = [ReviewerDimensionScore.model_validate(item) for item in dimension_scores]
    except ValidationError:
        return False
    return any(score.weight > 0 for score in parsed_scores)


def _has_score_artifact(store_like: Any, session_id: str) -> bool:
    scores = getattr(store_like, "scores", None)
    reports = getattr(store_like, "reports", None)
    return _store_get(scores, session_id) is not None or _store_get(reports, session_id) is not None


def _session_is_reportable(
    store_like: Any,
    *,
    session_id: str,
    tenant_id: str,
) -> bool:
    sessions = getattr(store_like, "sessions", None)
    if sessions is None:
        return True
    payload = _store_get(sessions, session_id)
    return (
        isinstance(payload, dict)
        and _tenant_id(payload) == tenant_id
        and payload.get("status") != "void"
        and not bool(payload.get("is_preview"))
    )


def _valid_adjudication_artifact(
    payload: dict[str, Any],
    rating_artifacts: list[dict[str, Any]],
    *,
    min_raters_per_session: int,
) -> bool:
    source_review_ids = {
        review_id
        for artifact in rating_artifacts
        if (review_id := _string_id(artifact.get("review_id"))) is not None
    }
    blind_review_ids = payload.get("blind_review_ids")
    if (
        not _string_id(payload.get("id"))
        or not isinstance(blind_review_ids, list)
        or len(blind_review_ids) < min_raters_per_session
        or not set(map(str, blind_review_ids)).issubset(source_review_ids)
        or not _string_id(payload.get("classification"))
        or not _string_id(payload.get("adjudicator_note"))
        or not _string_id(payload.get("model_id"))
        or not isinstance(payload.get("dimension_scores"), list)
        or not payload["dimension_scores"]
    ):
        return False
    receipts = [artifact.get("blindness_receipt") for artifact in rating_artifacts]
    instrument_hashes = {
        _string_id(receipt.get("instrument_hash"))
        for receipt in receipts
        if isinstance(receipt, dict)
    }
    rubric_versions = {
        _string_id(receipt.get("rubric_version"))
        for receipt in receipts
        if isinstance(receipt, dict)
    }
    return (
        len(instrument_hashes) == 1
        and _string_id(payload.get("instrument_hash")) in instrument_hashes
        and len(rubric_versions) == 1
        and _string_id(payload.get("rubric_version")) in rubric_versions
    )


def _model_dimension_scores(store_like: Any, session_id: str) -> dict[str, float] | None:
    return model_dimension_scores(_store_get(getattr(store_like, name, None), session_id) for name in ("scores", "reports"))


def _plural(value: int, singular: str, plural: str | None = None) -> str:
    return singular if value == 1 else (plural or f"{singular}s")


def _collect_assignment_hint(count: int) -> str:
    session_word = _plural(count, "session")
    return f"Score the new assessment {session_word} before assigning human raters."


def _rating_assignment_hint(item: AssessmentCalibrationSessionStatus, missing_count: int) -> str:
    if item.reviewer_ids:
        return (
            "Assign a reviewer who has not rated this session; "
            f"already rated by {', '.join(item.reviewer_ids)}."
        )
    reviewer_word = _plural(missing_count, "reviewer")
    return f"Assign {missing_count} independent {reviewer_word}."


def _build_collection_actions(
    *,
    session_statuses: list[AssessmentCalibrationSessionStatus],
    min_raters_per_session: int,
    remaining_scored_assessment_sessions: int,
    remaining_ready_sessions: int,
) -> list[AssessmentCalibrationCollectionAction]:
    actions: list[AssessmentCalibrationCollectionAction] = []
    if remaining_scored_assessment_sessions > 0:
        session_word = _plural(remaining_scored_assessment_sessions, "session")
        rating_word = _plural(min_raters_per_session, "rating")
        actions.append(
            AssessmentCalibrationCollectionAction(
                kind="collect_scored_assessment_sessions",
                count=remaining_scored_assessment_sessions,
                route="/assessments",
                label=(
                    f"Create and score {remaining_scored_assessment_sessions} more assessment {session_word}; "
                    f"each will need {min_raters_per_session} human {rating_word}."
                ),
                assignment_hint=_collect_assignment_hint(remaining_scored_assessment_sessions),
            )
        )

    incomplete_sessions = sorted(
        (item for item in session_statuses if not item.ready),
        key=lambda item: (max(0, min_raters_per_session - item.reviewer_count), item.session_id),
    )
    for item in incomplete_sessions[:remaining_ready_sessions]:
        missing_count = max(0, min_raters_per_session - item.reviewer_count)
        if missing_count > 0:
            rating_word = _plural(missing_count, "rating")
            actions.append(
                AssessmentCalibrationCollectionAction(
                    kind="add_human_ratings",
                    count=missing_count,
                    route=f"/review-queue/{item.session_id}?mode=blind",
                    label=(
                        f"Add {missing_count} more blind human {rating_word} for assessment session {item.session_id}."
                    ),
                    assignment_hint=_rating_assignment_hint(item, missing_count),
                    session_id=item.session_id,
                    run_id=item.run_id,
                    participant_id=item.participant_id,
                    reviewer_count=item.reviewer_count,
                    required_reviewer_count=min_raters_per_session,
                    reviewer_ids=item.reviewer_ids,
                )
            )
            continue
        if not item.agreement_observed:
            actions.append(
                AssessmentCalibrationCollectionAction(
                    kind="repair_rating_evidence",
                    count=1,
                    route=f"/review-queue/{item.session_id}",
                    label=f"Repair incompatible blind rating evidence for assessment session {item.session_id}.",
                    assignment_hint="Rescore the complete frozen rubric before comparing raters.",
                    session_id=item.session_id,
                    run_id=item.run_id,
                    participant_id=item.participant_id,
                    reviewer_count=item.reviewer_count,
                    required_reviewer_count=min_raters_per_session,
                    reviewer_ids=item.reviewer_ids,
                )
            )
            continue
        if not item.adjudication_complete:
            actions.append(
                AssessmentCalibrationCollectionAction(
                    kind="complete_adjudication",
                    count=1,
                    route=f"/review-queue/{item.session_id}?mode=adjudication",
                    label=f"Complete assisted adjudication for assessment session {item.session_id}.",
                    assignment_hint="Review individual rater scores before pooled and model summaries.",
                    session_id=item.session_id,
                    run_id=item.run_id,
                    participant_id=item.participant_id,
                    reviewer_count=item.reviewer_count,
                    required_reviewer_count=min_raters_per_session,
                    reviewer_ids=item.reviewer_ids,
                )
            )
    return actions


def evaluate_calibration_sample(
    store_like: Any,
    *,
    tenant_id: str,
    min_sessions: int = DEFAULT_MIN_SESSIONS,
    min_raters_per_session: int = DEFAULT_MIN_RATERS_PER_SESSION,
    task_family_id: UUID | None = None,
) -> AssessmentCalibrationSampleStatus:
    if min_sessions < 1:
        raise ValueError("min_sessions must be at least 1")
    if min_raters_per_session < 1:
        raise ValueError("min_raters_per_session must be at least 1")

    sql_store = isinstance(store_like, SQLStore)
    run_filters = {"organization_id": tenant_id}
    if task_family_id is not None:
        run_filters["task_family_id"] = str(task_family_id)
    assessment_run_ids = {
        str(payload.get("id"))
        for payload in store_like.assessment_runs.values_where(**run_filters)
        if _tenant_id(payload) == tenant_id
        and payload.get("id")
        and (
            task_family_id is None
            or str(payload.get("task_family_id")) == str(task_family_id)
        )
    }
    assessment_participants: list[dict[str, Any]] = []
    assessment_session_ids: set[str] = set()
    participant_conditions = []
    if sql_store:
        participant_conditions = [
            AssessmentParticipantModel.run_id.in_(assessment_run_ids),
            AssessmentParticipantModel.is_preview.is_(False), AssessmentParticipantModel.revoked_at.is_(None),
            AssessmentParticipantModel.session_id.in_(select(SessionModel.id).where(
                SessionModel.tenant_id == tenant_id, SessionModel.status != "void", SessionModel.is_preview.is_(False),
            )),
        ]
    for payload in store_like.assessment_participants.values_where(*participant_conditions, organization_id=tenant_id):
        if _tenant_id(payload) != tenant_id:
            continue
        if payload.get("revoked_at") or payload.get("status") == "revoked":
            continue
        if payload.get("is_preview"):
            continue
        run_id = _string_id(payload.get("run_id"))
        session_id = _string_id(payload.get("session_id"))
        participant_id = _string_id(payload.get("id"))
        if not run_id or run_id not in assessment_run_ids or not session_id or not participant_id:
            continue
        if not sql_store and not _session_is_reportable(
            store_like,
            session_id=session_id,
            tenant_id=tenant_id,
        ):
            continue
        assessment_participants.append(payload)
        assessment_session_ids.add(session_id)

    ignored_rating_artifact_count = 0
    reviewers_by_session: dict[str, set[str]] = defaultdict(set)
    rating_artifacts_by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
    rating_conditions = [CalibrationScoreModel.session_id.in_(assessment_session_ids)] if sql_store else []
    for payload in store_like.calibration_scores.values_where(*rating_conditions, tenant_id=tenant_id):
        if _tenant_id(payload) != tenant_id:
            continue
        session_id = _string_id(payload.get("session_id"))
        reviewer_id = _string_id(payload.get("reviewer_id"))
        if not session_id or session_id not in assessment_session_ids or not reviewer_id:
            continue
        if not _valid_human_rating_artifact(payload):
            ignored_rating_artifact_count += 1
            continue
        reviewers_by_session[session_id].add(reviewer_id)
        rating_artifacts_by_session[session_id].append(payload)

    adjudication_conditions = [CalibrationAdjudicationModel.session_id.in_(assessment_session_ids)] if sql_store else []
    adjudications_by_session = {
        session_id: payload
        for payload in store_like.calibration_adjudications.values_where(*adjudication_conditions, tenant_id=tenant_id)
        if _tenant_id(payload) == tenant_id
        and (session_id := _string_id(payload.get("session_id"))) is not None
    }

    artifacts = store_like
    if sql_store:
        # Preserve the offline artifact lookup contract, including score-id keys.
        with store_like._scores_session_factory() as db:
            reports = dict(db.execute(select(ReportModel.session_id, ReportModel.payload).where(
                ReportModel.tenant_id == tenant_id, ReportModel.session_id.in_(assessment_session_ids),
            )).all())
        artifacts = SimpleNamespace(
            scores={row["id"]: row for row in store_like.scores.values_where(
                ScoreResultModel.id.in_(assessment_session_ids), tenant_id=tenant_id,
            )}, reports=reports,
        )
    session_statuses: list[AssessmentCalibrationSessionStatus] = []
    seen_session_ids: set[str] = set()
    for payload in assessment_participants:
        run_id = _string_id(payload.get("run_id"))
        session_id = _string_id(payload.get("session_id"))
        participant_id = _string_id(payload.get("id"))
        if not run_id or run_id not in assessment_run_ids or not session_id or not participant_id:
            continue
        if session_id in seen_session_ids or not _has_score_artifact(artifacts, session_id):
            continue
        seen_session_ids.add(session_id)
        reviewer_ids = sorted(reviewers_by_session.get(session_id, set()))
        rating_artifacts = rating_artifacts_by_session.get(session_id, [])
        rater_scores = [
            AssessmentCalibrationRaterScore(
                reviewer_id=str(payload["reviewer_id"]),
                composite_score=float(payload["composite_score"]),
            )
            for payload in sorted(
                rating_artifacts,
                key=lambda row: str(row["reviewer_id"]),
            )
        ]
        agreement = inter_rater_agreement(rating_artifacts)
        blindness_complete = len(reviewer_ids) >= min_raters_per_session
        anchor_qualification_complete = blindness_complete and all(
            isinstance(payload.get("blindness_receipt"), dict)
            and bool(payload["blindness_receipt"].get("rubric_version"))
            and bool(payload["blindness_receipt"].get("instrument_hash"))
            for payload in rating_artifacts
        )
        agreement_observed = agreement is not None
        adjudication = adjudications_by_session.get(session_id)
        adjudication_complete = adjudication is not None and _valid_adjudication_artifact(
            adjudication,
            rating_artifacts,
            min_raters_per_session=min_raters_per_session,
        )
        model_scores = _model_dimension_scores(artifacts, session_id)
        human_model_agreement = human_vs_model_agreement(rating_artifacts, model_scores or {})
        ready = (
            blindness_complete
            and anchor_qualification_complete
            and agreement_observed
            and adjudication_complete
        )
        session_statuses.append(
            AssessmentCalibrationSessionStatus(
                session_id=session_id,
                run_id=run_id,
                participant_id=participant_id,
                reviewer_count=len(reviewer_ids),
                reviewer_ids=reviewer_ids,
                ready=ready,
                blindness_complete=blindness_complete,
                anchor_qualification_complete=anchor_qualification_complete,
                agreement_observed=agreement_observed,
                adjudication_complete=adjudication_complete,
                adjudication_id=(
                    _string_id(adjudication.get("id"))
                    if adjudication_complete and adjudication is not None
                    else None
                ),
                rater_scores=rater_scores,
                pooled_median=(
                    float(median(row.composite_score for row in rater_scores))
                    if rater_scores
                    else None
                ),
                inter_rater_agreement=agreement,
                human_vs_model_agreement=human_model_agreement.agreement,
                hvm_compared_dimensions=human_model_agreement.compared_dimensions,
                hvm_excluded_dimensions=human_model_agreement.excluded_dimensions,
                score_status=SCORING_PROTOCOL_RETIRED if model_scores is None else None,
            )
        )

    session_statuses.sort(key=lambda item: item.session_id)
    ready_session_ids = [item.session_id for item in session_statuses if item.ready]
    sessions_with_required_raters = sum(item.blindness_complete for item in session_statuses)
    unique_reviewers = sorted(
        {
            reviewer_id
            for item in session_statuses
            for reviewer_id in item.reviewer_ids
        }
    )
    remaining_scored_assessment_sessions = max(0, min_sessions - len(session_statuses))
    remaining_sessions_with_required_raters = max(0, min_sessions - sessions_with_required_raters)
    remaining_ready_sessions = max(0, min_sessions - len(ready_session_ids))
    missing_rater_counts = sorted(
        max(0, min_raters_per_session - item.reviewer_count)
        for item in session_statuses
        if not item.ready
    )
    existing_session_assignments = sum(missing_rater_counts[:remaining_ready_sessions])
    remaining_new_ready_sessions = max(0, remaining_ready_sessions - len(missing_rater_counts))
    remaining_rater_assignments = existing_session_assignments + (
        remaining_new_ready_sessions * min_raters_per_session
    )
    if len(session_statuses) < min_sessions:
        reason = "insufficient_scored_assessment_sessions"
    elif sum(item.blindness_complete for item in session_statuses) < min_sessions:
        reason = "insufficient_blind_human_rater_coverage"
    elif sum(item.anchor_qualification_complete for item in session_statuses) < min_sessions:
        reason = "incomplete_anchor_qualification"
    elif sum(item.agreement_observed for item in session_statuses) < min_sessions:
        reason = "missing_inter_rater_agreement_evidence"
    elif sum(item.adjudication_complete for item in session_statuses) < min_sessions:
        reason = "missing_calibration_adjudication"
    else:
        reason = "calibration_sample_ready"
    next_action: Literal[
        "collect_more_assessment_sessions",
        "add_human_ratings",
        "repair_rating_evidence",
        "complete_adjudications",
        "ready_for_claim_boundary_review",
    ]
    if reason == "calibration_sample_ready":
        next_action = "ready_for_claim_boundary_review"
    elif remaining_scored_assessment_sessions > 0:
        next_action = "collect_more_assessment_sessions"
    elif reason == "missing_inter_rater_agreement_evidence":
        next_action = "repair_rating_evidence"
    elif reason == "missing_calibration_adjudication":
        next_action = "complete_adjudications"
    else:
        next_action = "add_human_ratings"
    collection_actions = _build_collection_actions(
        session_statuses=session_statuses,
        min_raters_per_session=min_raters_per_session,
        remaining_scored_assessment_sessions=remaining_scored_assessment_sessions,
        remaining_ready_sessions=remaining_ready_sessions,
    )

    return AssessmentCalibrationSampleStatus(
        ok=reason == "calibration_sample_ready",
        reason=reason,
        tenant_id=tenant_id,
        task_family_id=task_family_id,
        min_sessions=min_sessions,
        min_raters_per_session=min_raters_per_session,
        scored_assessment_session_count=len(session_statuses),
        sessions_with_required_raters=sessions_with_required_raters,
        unique_reviewer_count=len(unique_reviewers),
        remaining_scored_assessment_sessions=remaining_scored_assessment_sessions,
        remaining_sessions_with_required_raters=remaining_sessions_with_required_raters,
        remaining_rater_assignments=remaining_rater_assignments,
        ignored_rating_artifact_count=ignored_rating_artifact_count,
        next_action=next_action,
        session_statuses=session_statuses,
        ready_session_ids=ready_session_ids,
        incomplete_sessions=[item for item in session_statuses if not item.ready][:12],
        collection_actions=collection_actions,
    )
