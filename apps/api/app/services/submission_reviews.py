from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from statistics import median
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import func, select

from app.core.security import UserContext
from app.db.router import get_session_for_tenant
from app.models.assessments import AssessmentParticipantModel, AssessmentRunModel
from app.models.entities import CalibrationScoreModel
from app.models.sessions import SessionModel
from app.schemas.contracts import (
    CalibrationAdjudicationCreateRequest,
    CalibrationAdjudicationRecord,
    CalibrationDimensionStat,
    CalibrationReviewer,
    CalibrationSnapshot,
    CalibrationSubmission,
    EmployerReviewQueueItem,
    HumanReviewRecord,
    ReviewerAnchorRow,
    ReviewerDimensionScore,
    ReviewerEvidenceHighlightCreateRequest,
    ReviewerEvidenceHighlightRecord,
    ReviewerMemoSection,
    ReviewerSubmissionMemo,
    ReviewerSubmissionSnapshot,
    ReviewerRaterScore,
    ReviewerRubricRow,
    ReviewerTelemetryRow,
    SubmissionReviewCreateRequest,
    SubmissionReviewRecord,
)
from app.services import employer_read_models
from app.services.ai_collaboration_signals import build_pro_intake_evidence_map
from app.services.analytics_events import emit_human_review_override
from app.services.blind_review import blind_item, blindness_receipt_for
from app.repositories.audit import audit
from app.services.calibration_records import DEFAULT_COHORT_ID, record_submission_calibration
from app.services.candidate_workspace import workspace_service
from app.services.instrument_snapshot import (
    InstrumentSnapshotError,
    require_instrument_snapshot,
    rubric_from_snapshot,
)
from app.services.calibration_sample import DEFAULT_MIN_RATERS_PER_SESSION
from app.services.cohort_report import display_dimension_score
from app.services.memory import sync_human_review_memory
from app.services.participant_identity import participant_identity_for_session
from app.services.retired_score_guard import refuse_retired_score
from app.repositories.runtime import scoring_repository, session_repository
from app.repositories.store import store
from app.services.submission_display import submission_display


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _reviewer_rationale(value: str | None) -> str:
    rationale = (value or "").strip()
    if not rationale:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Submission review rationale is required")
    return rationale


def _initials(label: str) -> str:
    parts = [part for part in label.replace("_", " ").split() if part]
    return "".join(part[0] for part in parts[:2]).upper() or "R"


def _session_for_tenant(session_id: UUID, tenant_id: str):
    session = session_repository.get_session(session_id)
    if (
        session is None
        or session.tenant_id != tenant_id
        or session.status == "void"
        or session.is_preview
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found")
    return session


def _case_from_session_snapshot(session) -> dict:
    instrument = require_instrument_snapshot(session.instrument_snapshot)
    case = instrument.get("case")
    if not isinstance(case, dict):
        raise InstrumentSnapshotError(
            "session_instrument_snapshot_malformed:case"
        )
    return case


def _reviews_for_session(session_id: UUID, tenant_id: str) -> list[SubmissionReviewRecord]:
    rows = [
        SubmissionReviewRecord.model_validate(payload)
        for payload in store.submission_reviews.values_where(tenant_id=tenant_id, session_id=str(session_id))
        if payload.get("tenant_id") == tenant_id and str(payload.get("session_id")) == str(session_id)
    ]
    return sorted(rows, key=lambda row: row.created_at)


def _review_for_reviewer(session_id: UUID, tenant_id: str, reviewer_id: str) -> SubmissionReviewRecord | None:
    for review in _reviews_for_session(session_id, tenant_id):
        if review.reviewer_id == reviewer_id:
            return review
    return None


def _blind_reviews(session_id: UUID, tenant_id: str) -> list[SubmissionReviewRecord]:
    return [
        review
        for review in _reviews_for_session(session_id, tenant_id)
        if review.review_mode == "blind_calibration" and review.blindness_receipt is not None
    ]


def _adjudication_for_session(session_id: UUID, tenant_id: str) -> CalibrationAdjudicationRecord | None:
    for payload in store.calibration_adjudications.values_where(tenant_id=tenant_id, session_id=str(session_id)):
        if payload.get("tenant_id") == tenant_id and str(payload.get("session_id")) == str(session_id):
            return CalibrationAdjudicationRecord.model_validate(payload)
    return None


def _has_assessment_participant(session_id: UUID, tenant_id: str) -> bool:
    with get_session_for_tenant(tenant_id) as db:
        return db.scalar(select(select(AssessmentParticipantModel.id).where(
            AssessmentParticipantModel.organization_id == tenant_id,
            AssessmentParticipantModel.session_id == str(session_id),
            AssessmentParticipantModel.is_preview.is_(False), AssessmentParticipantModel.revoked_at.is_(None),
            AssessmentParticipantModel.run_id.in_(select(AssessmentRunModel.id).where(
                AssessmentRunModel.organization_id == tenant_id,
            )),
        ).exists()))


def _can_accept_initial_assessment_calibration_review(
    *,
    session_id: UUID,
    tenant_id: str,
    existing_reviews: list[SubmissionReviewRecord],
) -> bool:
    if len(existing_reviews) >= DEFAULT_MIN_RATERS_PER_SESSION:
        return False
    if scoring_repository.get_report(session_id) is None:
        return False
    return _has_assessment_participant(session_id, tenant_id)


def _cohort_scores(tenant_id: str, cohort_id: str = DEFAULT_COHORT_ID) -> list[dict]:
    scores: list[dict] = []
    sessions = select(SessionModel.id).where(
        SessionModel.tenant_id == tenant_id, SessionModel.status != "void", SessionModel.is_preview.is_(False),
    )
    for payload in store.calibration_scores.values_where(
        CalibrationScoreModel.session_id.in_(sessions), tenant_id=tenant_id, cohort_id=cohort_id,
    ):
        if (
            payload.get("tenant_id") != tenant_id
            or payload.get("cohort_id") != cohort_id
        ):
            continue
        scores.append(payload)
    return scores


def _cohort_median(tenant_id: str) -> float | None:
    sessions = select(SessionModel.id).where(
        SessionModel.tenant_id == tenant_id, SessionModel.status != "void", SessionModel.is_preview.is_(False),
    )
    score = CalibrationScoreModel.composite_score
    with get_session_for_tenant(tenant_id) as db:
        lower, upper = db.execute(select(
            func.percentile_disc(0.5).within_group(score),
            func.percentile_disc(0.5).within_group(score.desc()),
        ).where(
            CalibrationScoreModel.tenant_id == tenant_id, CalibrationScoreModel.cohort_id == DEFAULT_COHORT_ID,
            CalibrationScoreModel.session_id.in_(sessions),
        )).one()
    # Keep the original Python midpoint arithmetic and rounding.
    return round((lower + upper) / 2, 2) if lower is not None else None


def _score_to_five_point(value: float | None) -> float | None:
    if value is None:
        return None
    if value <= 1:
        return round(value * 5, 1)
    return round(value, 1)


def _weighted_composite(dimension_scores: list[ReviewerDimensionScore]) -> float:
    total_weight = sum(item.weight for item in dimension_scores)
    if total_weight <= 0:
        return round(sum(item.score for item in dimension_scores) / len(dimension_scores), 1)
    total = sum(item.score * item.weight for item in dimension_scores)
    return round(total / total_weight, 1)


def _rubric_for_session(
    session_id: UUID,
    *,
    score_source: str = "model",
    blind_reviews: list[SubmissionReviewRecord] | None = None,
) -> list[ReviewerRubricRow]:
    session = session_repository.get_session(session_id)
    if session is None:
        return []
    report = scoring_repository.get_report(session_id)
    rubric = rubric_from_snapshot(session.instrument_snapshot)
    reviewer_scores: dict[str, list[float]] = {}
    for review in blind_reviews or []:
        for dimension_score in review.dimension_scores:
            reviewer_scores.setdefault(dimension_score.name, []).append(dimension_score.score)
    rows: list[ReviewerRubricRow] = []
    for dimension in rubric.dimensions:
        name = dimension.key.replace("_", " ").title()
        model_score = None
        if report is not None:
            model_score = report.score_result.dimension_scores.get(dimension.key)
        if score_source == "unrated":
            rubric_score = None
        elif score_source == "human_median":
            values = reviewer_scores.get(name, [])
            rubric_score = round(median(values), 1) if values else None
        else:
            if model_score is None:
                continue
            rubric_score = _score_to_five_point(model_score)
        rows.append(
            ReviewerRubricRow(
                name=name,
                weight=round(float(dimension.weight) * 100, 2),
                score=rubric_score,
                score_bands=dimension.score_bands,
            )
        )
    return rows


def _validate_blind_scores(session_id: UUID, scores: list[ReviewerDimensionScore]) -> None:
    expected = {
        row.name: row.weight
        for row in _rubric_for_session(session_id, score_source="unrated")
    }
    submitted = {row.name: row.weight for row in scores}
    if submitted != expected:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Blind calibration ratings must cover the complete frozen rubric",
        )


def _memo_for_session(
    session_id: UUID,
    *,
    include_reviewer_highlights: bool = True,
) -> ReviewerSubmissionMemo:
    session = session_repository.get_session(session_id)
    case = _case_from_session_snapshot(session) if session is not None else None
    retained_response = session.final_response if session is not None else None
    final_response = (
        submission_display(retained_response).text
        if retained_response
        else "No submitted response was retained."
    )
    words = [word for word in final_response.split() if word]
    return ReviewerSubmissionMemo(
        case_label=(str(case["title"]) if case is not None else "Assessment submission"),
        case_id=str(case["id"]) if case is not None else str(session_id),
        word_count=len(words),
        citation_count=None,
        sections=[
            ReviewerMemoSection(
                heading="Submission",
                spans=(
                    _memo_spans_with_reviewer_highlights(session_id, retained_response)
                    if retained_response and include_reviewer_highlights
                    else [final_response]
                ),
            )
        ],
    )


def _reviewer_highlight_records(
    session_id: UUID,
    final_response: str,
) -> list[ReviewerEvidenceHighlightRecord]:
    records: list[ReviewerEvidenceHighlightRecord] = []
    for event in session_repository.list_events(session_id):
        if event.get("event_type") != "reviewer_evidence_highlight_added":
            continue
        payload = event.get("payload")
        if not isinstance(payload, dict):
            raise RuntimeError("Reviewer evidence highlight payload must be an object")
        try:
            start_offset = int(payload["start_offset"])
            end_offset = int(payload["end_offset"])
            selected_text = final_response[start_offset:end_offset]
            expected_hash = str(payload["content_hash"])
            if not selected_text or hashlib.sha256(selected_text.encode("utf-8")).hexdigest() != expected_hash:
                raise ValueError("highlight content reference does not match the submitted response")
            records.append(
                ReviewerEvidenceHighlightRecord(
                    id=UUID(str(payload["annotation_id"])),
                    session_id=session_id,
                    reviewer_id=str(payload["reviewer_id"]),
                    tone=str(payload["tone"]),
                    text=selected_text,
                    start_offset=start_offset,
                    end_offset=end_offset,
                    created_at=event["occurred_at"],
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError(f"Invalid reviewer evidence highlight: {exc}") from exc
    return sorted(records, key=lambda record: (record.start_offset, record.end_offset, str(record.id)))


def _memo_spans_with_reviewer_highlights(session_id: UUID, final_response: str) -> list[object]:
    display = submission_display(final_response)
    highlights = _reviewer_highlight_records(session_id, final_response)
    spans: list[object] = []
    cursor = 0
    for highlight in highlights:
        start = display.to_display(highlight.start_offset)
        end = display.to_display(highlight.end_offset)
        if start < cursor:
            raise RuntimeError("Reviewer evidence highlights overlap")
        if start > cursor:
            spans.append(display.text[cursor:start])
        spans.append(
            {
                "annotation_id": str(highlight.id),
                "tone": highlight.tone,
                "text": display.text[start:end],
            }
        )
        cursor = end
    if cursor < len(display.text):
        spans.append(display.text[cursor:])
    return spans or [display.text]


def add_reviewer_evidence_highlight(
    session_id: UUID,
    payload: ReviewerEvidenceHighlightCreateRequest,
    user: UserContext,
) -> ReviewerEvidenceHighlightRecord:
    session = _session_for_tenant(session_id, user.tenant_id)
    final_response = session.final_response
    if not final_response:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Submitted response is unavailable for evidence highlighting",
        )
    # Reviewers select in the displayed text; highlights stay keyed to the stored text.
    display = submission_display(final_response)
    if payload.end_offset > len(display.text):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Evidence highlight offsets exceed the submitted response",
        )
    start_offset = display.to_raw(payload.start_offset)
    end_offset = display.to_raw(payload.end_offset)
    if end_offset <= start_offset:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Evidence highlight must select submitted text",
        )
    for existing in _reviewer_highlight_records(session_id, final_response):
        if start_offset < existing.end_offset and end_offset > existing.start_offset:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Evidence highlight overlaps an existing highlight",
            )

    selected_text = final_response[start_offset:end_offset]
    annotation_id = uuid4()
    content_hash = hashlib.sha256(selected_text.encode("utf-8")).hexdigest()
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "reviewer_evidence_highlight_added",
                "payload": {
                    "annotation_id": str(annotation_id),
                    "reviewer_id": user.user_id,
                    "tone": payload.tone,
                    "start_offset": start_offset,
                    "end_offset": end_offset,
                    "source_field": "sessions.final_response",
                    "content_hash": content_hash,
                },
            }
        ],
        producer="reviewer",
    )
    audit(
        user,
        "highlight",
        "submission_evidence",
        str(session_id),
        {
            "annotation_id": str(annotation_id),
            "tone": payload.tone,
            "start_offset": start_offset,
            "end_offset": end_offset,
        },
    )
    return ReviewerEvidenceHighlightRecord(
        id=annotation_id,
        session_id=session_id,
        reviewer_id=user.user_id,
        tone=payload.tone,
        text=display.text[payload.start_offset : payload.end_offset],
        start_offset=start_offset,
        end_offset=end_offset,
        created_at=_now(),
    )


def _is_candidate_workspace_session(session) -> bool:
    require_instrument_snapshot(session.instrument_snapshot)
    return (
        isinstance(session.policy, dict)
        and session.policy.get("workspace_runtime") == "candidate_workspace"
    )


def _telemetry_for_session(session_id: UUID) -> list[ReviewerTelemetryRow]:
    session = session_repository.get_session(session_id)
    events = session_repository.list_events(session_id)
    event_counts: dict[str, int] = {}
    for event in events:
        event_type = str(event.get("event_type", ""))
        event_counts[event_type] = event_counts.get(event_type, 0) + 1
    rows = [
        ReviewerTelemetryRow(label="Events captured", value=str(len(events)), series=[len(events)], tone="navy"),
        ReviewerTelemetryRow(label="AI Assistant queries", value=str(event_counts.get("copilot_invoked", 0)), series=[0, event_counts.get("copilot_invoked", 0)], tone="purple"),
        ReviewerTelemetryRow(label="Verification steps", value=str(event_counts.get("verification_step_completed", 0)), series=[0, event_counts.get("verification_step_completed", 0)], tone="navy"),
        ReviewerTelemetryRow(label="Policy flags", value=str(event_counts.get("sql_query_error", 0)), series=[0, event_counts.get("sql_query_error", 0)], tone="warn"),
    ]
    if session is not None and _is_candidate_workspace_session(session):
        evidence = build_pro_intake_evidence_map(
            events,
            final_response=session.final_response,
            workspace_artifacts=workspace_service.list_artifacts(str(session_id)),
            attempt_2_delta_computed=employer_read_models._report_attempt_2_delta_computed(session),
        )
        rows.extend(
            [
                ReviewerTelemetryRow(
                    label="PRO Intake artifact opens",
                    value=str(evidence["artifact_open_count"]),
                    series=[evidence["artifact_open_count"]],
                    tone="navy",
                ),
                ReviewerTelemetryRow(
                    label="PRO Intake prompts",
                    value=str(evidence["prompt_count"]),
                    series=[evidence["prompt_count"]],
                    tone="purple",
                ),
                ReviewerTelemetryRow(
                    label="PRO Intake assistant actions",
                    value=str(evidence["assistant_action_count"]),
                    series=[evidence["assistant_action_count"]],
                    tone="purple",
                ),
                ReviewerTelemetryRow(
                    label="PRO Intake edits after AI response",
                    value=str(evidence["edit_after_ai_response_count"]),
                    series=[evidence["edit_after_ai_response_count"]],
                    tone="navy",
                ),
                ReviewerTelemetryRow(
                    label="PRO Intake checks logged",
                    value=str(evidence["checks_log_count"]),
                    series=[evidence["checks_log_count"]],
                    tone="navy",
                ),
                ReviewerTelemetryRow(
                    label="PRO Intake claim audit artifacts",
                    value=str(evidence["claim_audit_count"]),
                    series=[evidence["claim_audit_count"]],
                    tone="navy",
                ),
                ReviewerTelemetryRow(
                    label="PRO Intake final outputs",
                    value=str(evidence["final_output_count"]),
                    series=[evidence["final_output_count"]],
                    tone="navy",
                ),
                ReviewerTelemetryRow(
                    label="PRO Intake Task 2 delta (computed)",
                    value=str(evidence["attempt_2_delta_count"]),
                    series=[evidence["attempt_2_delta_count"]],
                    tone="navy",
                ),
            ]
        )
    return rows


def _calibration_followup_queue_item(
    *,
    session_id: UUID,
    tenant_id: str,
    reviews: list[SubmissionReviewRecord],
    current_user_id: str | None,
) -> EmployerReviewQueueItem:
    session = _session_for_tenant(session_id, tenant_id)
    report = scoring_repository.get_report(session_id)
    case = _case_from_session_snapshot(session)
    identity = participant_identity_for_session(session)
    updated_at = max((_as_utc(review.updated_at) for review in reviews), default=_as_utc(session.updated_at))
    reviewer_ids = {review.reviewer_id for review in reviews if review.reviewer_id}
    return EmployerReviewQueueItem(
        session_id=session.id,
        candidate_id=session.candidate_id,
        candidate_label=identity.candidate_label,
        candidate_email=identity.candidate_email,
        case_id=UUID(str(case["id"])),
        case_title=str(case["title"]),
        category=None,
        score_out_of_5=(
            display_dimension_score(report.score_result.overall_score)
            if report is not None and report.score_result.overall_score is not None
            else None
        ),
        flag_count=len(report.score_result.trigger_codes) if report is not None else 0,
        status="calibration_followup",
        reason="Additional human rater requested for assessment calibration coverage.",
        reviewer_note=None,
        resolution=None,
        created_at=session.updated_at,
        updated_at=updated_at,
        reviewer_count=len(reviewer_ids),
        required_reviewer_count=DEFAULT_MIN_RATERS_PER_SESSION,
        current_user_has_reviewed=current_user_id in reviewer_ids if current_user_id is not None else False,
    )


def _median(values: list[float]) -> float:
    return float(median(values)) if values else 0.0


def _aggregate_human_review_record(
    *,
    session_id: UUID,
    tenant_id: str,
    reviews: list[SubmissionReviewRecord],
    updated_at: datetime,
) -> HumanReviewRecord:
    ordered = sorted(reviews, key=lambda review: _as_utc(review.created_at))
    dimension_labels = [
        score.name
        for review in ordered
        for score in review.dimension_scores
    ]
    seen_labels: set[str] = set()
    labels: list[str] = []
    for label in dimension_labels:
        if label not in seen_labels:
            seen_labels.add(label)
            labels.append(label)
    dimension_overrides: dict[str, float] = {}
    for label in labels:
        values = [
            score.score / 5
            for review in ordered
            for score in review.dimension_scores
            if score.name == label
        ]
        if values:
            dimension_overrides[label] = round(_median(values), 3)

    if len(ordered) == 1:
        notes_markdown = ordered[0].reviewer_note
        reviewer_id = ordered[0].reviewer_id
        tags = ["submission_review"]
    else:
        notes_markdown = "\n\n".join(
            f"{review.reviewer_id}: {review.reviewer_note}"
            for review in ordered
            if review.reviewer_note
        )
        reviewer_id = "calibration_panel"
        tags = ["submission_review", "multi_rater_calibration"]

    return HumanReviewRecord(
        session_id=session_id,
        tenant_id=tenant_id,
        review_status="overridden",
        notes_markdown=notes_markdown,
        tags=tags,
        override_overall_score=round(_median([review.composite_score / 5 for review in ordered]), 3),
        dimension_overrides=dimension_overrides,
        reviewer_id=reviewer_id,
        created_at=_as_utc(ordered[0].created_at),
        updated_at=updated_at,
    )


def get_submission_snapshot(
    session_id: UUID,
    user: UserContext,
    *,
    review_mode: str = "assisted_review",
) -> ReviewerSubmissionSnapshot:
    session = _session_for_tenant(session_id, user.tenant_id)
    navigation = employer_read_models.submission_navigation(user.tenant_id, session_id)
    item = None
    if navigation is not None:
        items = employer_read_models.review_queue(
            user.tenant_id, current_user_id=user.user_id,
            session_ids=select(SessionModel.id).where(SessionModel.id == str(session_id)),
        ).items
        item = next((row for row in items if row.session_id == session_id), None)
    reviews = _reviews_for_session(session_id, user.tenant_id)
    if item is None and not reviews:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found")
    if item is None:
        item = _calibration_followup_queue_item(
            session_id=session_id,
            tenant_id=user.tenant_id,
            reviews=reviews,
            current_user_id=user.user_id,
        )
        index = 0
        queue_total = 1
        prev_session_id = None
        next_session_id = None
    else:
        index = navigation["position"] - 1
        queue_total = navigation["total"]
        prev_session_id = navigation["previous"]
        next_session_id = navigation["next"]
    # L539: every mode refuses a retired session; the blind page has no score, but its rating refuses.
    refuse_retired_score(session_id, tenant_id=user.tenant_id)
    cohort_median = _cohort_median(user.tenant_id)
    anchors: list[ReviewerAnchorRow] = []
    blind_reviews = _blind_reviews(session_id, user.tenant_id)
    if review_mode == "blind_calibration":
        if _review_for_reviewer(session_id, user.tenant_id, user.user_id) is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Reviewer already submitted an immutable rating for this session",
            )
        return ReviewerSubmissionSnapshot(
            review_mode="blind_calibration",
            item=blind_item(item, session_id),
            queue_position=1,
            queue_total=1,
            prev_session_id=None,
            next_session_id=None,
            memo=_memo_for_session(session_id, include_reviewer_highlights=False),
            rubric=_rubric_for_session(session_id, score_source="unrated"),
            cohort_median=None,
            ai_score=None,
            telemetry=[],
            anchors=[],
            blindness_receipt=blindness_receipt_for(session, user.user_id),
            rater_scores=[],
        )
    report = scoring_repository.get_report(session_id)
    if review_mode == "assisted_adjudication":
        if len(blind_reviews) < DEFAULT_MIN_RATERS_PER_SESSION:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Assisted adjudication requires two immutable blind ratings",
            )
        rater_scores = [
            ReviewerRaterScore(
                review_id=review.id,
                reviewer_id=review.reviewer_id,
                score=review.composite_score,
                dimension_scores=review.dimension_scores,
            )
            for review in sorted(blind_reviews, key=lambda row: row.reviewer_id)
        ]
        return ReviewerSubmissionSnapshot(
            review_mode="assisted_adjudication",
            item=item,
            queue_position=index + 1,
            queue_total=queue_total,
            prev_session_id=prev_session_id,
            next_session_id=next_session_id,
            memo=_memo_for_session(session_id),
            rubric=_rubric_for_session(
                session_id,
                score_source="human_median",
                blind_reviews=blind_reviews,
            ),
            cohort_median=cohort_median,
            ai_score=_score_to_five_point(report.score_result.overall_score) if report is not None else None,
            telemetry=_telemetry_for_session(session_id),
            anchors=anchors,
            blindness_receipt=None,
            rater_scores=rater_scores,
        )
    return ReviewerSubmissionSnapshot(
        review_mode="assisted_review",
        item=item,
        queue_position=index + 1,
        queue_total=queue_total,
        prev_session_id=prev_session_id,
        next_session_id=next_session_id,
        memo=_memo_for_session(session_id),
        rubric=_rubric_for_session(session_id),
        cohort_median=cohort_median,
        ai_score=_score_to_five_point(report.score_result.overall_score) if report is not None else None,
        telemetry=_telemetry_for_session(session_id),
        anchors=anchors,
    )


def submit_review(session_id: UUID, payload: SubmissionReviewCreateRequest, user: UserContext) -> SubmissionReviewRecord:
    session = _session_for_tenant(session_id, user.tenant_id)
    # L539: refuse before any write; the review records and the override analytics read the served score.
    refuse_retired_score(session_id, tenant_id=user.tenant_id)
    existing_reviews = _reviews_for_session(session_id, user.tenant_id)
    if _review_for_reviewer(session_id, user.tenant_id, user.user_id) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Submission already has a submitted review from this reviewer",
        )
    row = store.review_queue.get(session_id)
    has_open_queue_item = row is not None and row.get("tenant_id") == user.tenant_id and row.get("status") == "open"
    if not existing_reviews and not has_open_queue_item and not _can_accept_initial_assessment_calibration_review(
        session_id=session_id,
        tenant_id=user.tenant_id,
        existing_reviews=existing_reviews,
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Open review queue item not found")

    reviewer_note = _reviewer_rationale(payload.reviewer_note)
    blindness_receipt = None
    if payload.review_mode == "blind_calibration":
        blindness_receipt = blindness_receipt_for(session, user.user_id)
        if payload.blindness_receipt_id != blindness_receipt.receipt_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Blindness receipt does not match the frozen reviewer packet",
            )
        _validate_blind_scores(session_id, payload.dimension_scores)
    now = _now()
    review = SubmissionReviewRecord(
        tenant_id=user.tenant_id,
        session_id=session_id,
        reviewer_id=user.user_id,
        review_mode=payload.review_mode,
        decision=payload.decision,
        reviewer_note=reviewer_note,
        blindness_receipt=blindness_receipt,
        dimension_scores=payload.dimension_scores,
        composite_score=_weighted_composite(payload.dimension_scores),
        created_at=now,
        updated_at=now,
    )
    store.submission_reviews[review.id] = review.model_dump(mode="json")
    reviews = [*existing_reviews, review]

    calibration_record = record_submission_calibration(
        tenant_id=user.tenant_id,
        session_id=session_id,
        review=review,
        dimension_scores=payload.dimension_scores,
    )

    if payload.review_mode == "assisted_review":
        assisted_reviews = [
            item for item in reviews if item.review_mode == "assisted_review"
        ]
        human_review = _aggregate_human_review_record(
            session_id=session_id,
            tenant_id=user.tenant_id,
            reviews=assisted_reviews,
            updated_at=now,
        )
        store.human_reviews[session_id] = human_review.model_dump(mode="json")
        sync_human_review_memory(human_review)
        emit_human_review_override(
            session=session,
            override_overall_score=human_review.override_overall_score,
            dimension_overrides=human_review.dimension_overrides,
        )

    if not existing_reviews and row is not None:
        resolved = {
            **row,
            "status": "resolved",
            "resolution": payload.decision or "blind_rating_submitted",
            "reviewer_note": reviewer_note,
            "updated_at": now.isoformat(),
        }
        store.review_queue[session_id] = resolved

    audit(
        user,
        "submit",
        "submission_review",
        str(session_id),
        {
            "review_id": str(review.id),
            "calibration_cohort_id": calibration_record["calibration_cohort_id"],
            "review_mode": payload.review_mode,
            "decision": payload.decision,
            "rationale_present": True,
            "rationale_length": len(reviewer_note),
            "reviewer_count": len(reviews),
        },
    )
    return review


def submit_calibration_adjudication(
    session_id: UUID,
    payload: CalibrationAdjudicationCreateRequest,
    user: UserContext,
) -> CalibrationAdjudicationRecord:
    session = _session_for_tenant(session_id, user.tenant_id)
    if _adjudication_for_session(session_id, user.tenant_id) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Calibration adjudication already exists for this session",
        )
    blind_reviews = _blind_reviews(session_id, user.tenant_id)
    if len(blind_reviews) < DEFAULT_MIN_RATERS_PER_SESSION:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Calibration adjudication requires two immutable blind ratings",
        )
    _validate_blind_scores(session_id, payload.dimension_scores)
    report = scoring_repository.get_report(session_id)
    if report is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Scored report is required for adjudication")
    receipt = blindness_receipt_for(session, user.user_id)
    adjudicator_note = payload.adjudicator_note.strip()
    if not adjudicator_note:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Calibration adjudication rationale is required",
        )
    record = CalibrationAdjudicationRecord(
        tenant_id=user.tenant_id,
        session_id=session_id,
        adjudicator_id=user.user_id,
        classification=payload.classification,
        dimension_scores=payload.dimension_scores,
        adjudicator_note=adjudicator_note,
        blind_review_ids=sorted(str(review.id) for review in blind_reviews),
        instrument_hash=receipt.instrument_hash,
        rubric_version=receipt.rubric_version,
        model_id=report.score_result.model_id,
    )
    store.calibration_adjudications[record.id] = record.model_dump(mode="json")
    audit(
        user,
        "create",
        "calibration_adjudication",
        str(session_id),
        {
            "adjudication_id": str(record.id),
            "classification": record.classification,
            "blind_review_count": len(record.blind_review_ids),
            "instrument_hash": record.instrument_hash,
            "rubric_version": record.rubric_version,
            "model_id": record.model_id,
        },
    )
    return record


def get_calibration_snapshot(cohort_id: str, user: UserContext) -> CalibrationSnapshot:
    scores = _cohort_scores(user.tenant_id, cohort_id)
    reviewer_ids = sorted({str(row["reviewer_id"]) for row in scores})
    session_ids = sorted({str(row["session_id"]) for row in scores})
    reviewers = [
        CalibrationReviewer(id=reviewer_id, initials=_initials(reviewer_id), name=reviewer_id, role="Reviewer")
        for reviewer_id in reviewer_ids
    ]
    submissions = [
        CalibrationSubmission(
            id=UUID(session_id),
            anchor=False,
            median=round(median([float(row["composite_score"]) for row in scores if str(row["session_id"]) == session_id]), 2),
        )
        for session_id in session_ids
    ]
    matrix: list[list[float | None]] = []
    for reviewer_id in reviewer_ids:
        row: list[float | None] = []
        for session_id in session_ids:
            match = next(
                (
                    score
                    for score in scores
                    if str(score["reviewer_id"]) == reviewer_id and str(score["session_id"]) == session_id
                ),
                None,
            )
            row.append(round(float(match["composite_score"]), 2) if match is not None else None)
        matrix.append(row)

    dimensions = _calibration_dimensions(scores)
    n_complete_pairs = sum(
        (n_scored * (n_scored - 1)) // 2
        for col in range(len(session_ids))
        if (n_scored := sum(row[col] is not None for row in matrix)) >= 2
    )
    return CalibrationSnapshot(
        cohort_id=cohort_id,
        cohort_label="Default calibration cohort" if cohort_id == DEFAULT_COHORT_ID else cohort_id,
        case_id=None,
        n_sessions=len(session_ids),
        n_raters=len(reviewer_ids),
        n_complete_pairs=n_complete_pairs,
        reviewers=reviewers,
        submissions=submissions,
        matrix=matrix,
        dimensions=dimensions,
        live_cell={"row": 0, "col": 0},
        anchors=[],
    )


def _calibration_dimensions(scores: list[dict]) -> list[CalibrationDimensionStat]:
    by_dim: dict[str, list[float]] = {}
    for score in scores:
        for item in score.get("dimension_scores", []):
            name = str(item.get("name", "Dimension"))
            by_dim.setdefault(name, []).append(float(item.get("score", 0)))
    return [
        CalibrationDimensionStat(dim=name, n=len(values))
        for name, values in sorted(by_dim.items())
    ]
