from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
import re
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import and_, case, func, select, text

from app.db.router import get_session_for_tenant
from app.repositories.serving_report_reads import serving_result_keys
from app.repositories.session_reads import CaseIdentity, SessionIndexRead, recent_sessions, session_index
from app.schemas.instrument_integrity import validated_snapshot_case
from app.schemas.score_protocols import retired_protocol_clause
from app.models.assessments import (
    AssessmentParticipantModel,
    AssessmentRunModel,
)
from app.models.entities import (
    HumanReviewModel,
    ReportModel,
    ReviewQueueModel,
    ScoreResultModel,
    SubmissionReviewModel,
)
from app.models.jobs import (
    JobRunModel,
)
from app.models.sessions import (
    SessionModel,
)

from app.content.formats import resolve_format
from app.schemas.cases import (
    CaseSpec,
)
from app.schemas.contracts import (
    EmployerCandidateListResponse,
    EmployerCandidateRow,
    EmployerCohortDashboardResponse,
    EmployerCohortDashStat,
    EmployerCohortRow,
    EmployerDashboardResponse,
    EmployerRecentSession,
    EmployerReportDetailResponse,
    EmployerReportEvidenceSummary,
    EmployerReviewQueueItem,
    EmployerReviewQueueResponse,
    HumanReviewRecord,
    ReportSummary,
    ReportSummaryDimension,
    ScoringVersionLock,
)
from app.schemas.workspace import (
    Deliverable,
)
from app.schemas.sessions import (
    Session,
)
from app.services.ai_collaboration_signals import build_pro_intake_evidence_map
from app.services.calibration_sample import DEFAULT_MIN_RATERS_PER_SESSION
from app.services.candidate_workspace import workspace_service
from app.services.cohort_report import display_dimension_score
from app.services.cowork_brief import cowork_deliverable_progress
from app.services.cowork_session import is_cowork_workspace_session
from app.services.deliverable_utils import list_session_deliverables
from app.services.employer_report_scores import (
    flag_count, score_status,
)
from app.services.fluency_framework import FLUENCY_DEFINITIONS
from app.services.llm_call_records import llm_usage_diagnostics_for_session
from app.services.org_directory import (
    get_organization,
)
from app.services.participant_identity import participant_identities_by_session, participant_identity_for_session
from app.services.report_diagnostics import report_diagnostics_from_events
from app.services.retired_score_guard import report_unless_retired
from app.repositories.runtime import case_repository, scoring_repository, session_repository
from app.services.public_scores import public_report, public_score_trigger_codes
from app.services import staff_review_queries
from app.repositories.store import store



def _now() -> datetime:
    return datetime.now(timezone.utc)


def _reportable_session_conditions(tenant_id: str):
    return (
        SessionModel.tenant_id == tenant_id, SessionModel.status != "void", SessionModel.is_preview.is_(False),
        ~select(AssessmentParticipantModel.id).where(
            AssessmentParticipantModel.organization_id == tenant_id,
            AssessmentParticipantModel.session_id == SessionModel.id,
            AssessmentParticipantModel.revoked_at.is_not(None),
        ).exists(),
    )


def _reportable_sessions(tenant_id: str, *, session_ids=None, limit: int | None = None):
    query = select(SessionModel.id).where(*_reportable_session_conditions(tenant_id)).order_by(SessionModel.updated_at.desc())
    if session_ids is not None:
        query = query.where(SessionModel.id.in_(session_ids))
    if limit is not None:
        # Match the stable Python created_at sort over the repository's updated_at order.
        ordered = select(SessionModel.id, func.row_number().over(
            order_by=SessionModel.updated_at.desc(),
        ).label("ordinal")).where(*_reportable_session_conditions(tenant_id)).subquery()
        query = query.join(ordered, ordered.c.id == SessionModel.id).order_by(None).order_by(
            SessionModel.created_at.desc(), ordered.c.ordinal,
        ).limit(limit)
    with get_session_for_tenant(tenant_id) as db:
        return recent_sessions(db, query) if limit is not None else session_index(db, query)


def _record_tenant_id(payload: dict) -> str | None:
    value = payload.get("tenant_id") or payload.get("organization_id")
    return str(value) if value else None


def _open_review_queue_records(
    tenant_id: str, session_ids=None,
) -> list[tuple[dict, Session]]:
    queue_ids = select(ReviewQueueModel.session_id).where(
        ReviewQueueModel.tenant_id == tenant_id, ReviewQueueModel.status == "open",
    )
    conditions = []
    if session_ids is not None:
        conditions.append(ReviewQueueModel.session_id.in_(session_ids))
        queue_ids = queue_ids.where(*conditions)
    reportable_by_id = {session.id: session for session in _reportable_sessions(tenant_id, session_ids=queue_ids)}
    records: list[tuple[dict, Session]] = []
    for payload in store.review_queue.values_where(*conditions, tenant_id=tenant_id, status="open"):
        if (
            _record_tenant_id(payload) != tenant_id
            or payload.get("status") != "open"
        ):
            continue
        session = reportable_by_id.get(UUID(str(payload["session_id"])))
        if session is not None:
            records.append((payload, session))
    return records


def _assessment_run_by_id(tenant_id: str) -> dict[UUID, dict]:
    result: dict[UUID, dict] = {}
    for payload in store.assessment_runs.values_where(organization_id=tenant_id):
        if _record_tenant_id(payload) != tenant_id:
            continue
        result[UUID(str(payload["id"]))] = payload
    return result


def _case_for_session(session: Session | SessionIndexRead) -> CaseSpec | CaseIdentity | None:
    if isinstance(session, SessionIndexRead):
        return session.case
    return validated_snapshot_case(session.instrument_snapshot, tenant_id=session.tenant_id)


def _category_for_case(case: CaseSpec | CaseIdentity | None) -> str | None:
    if case is None:
        return None
    return str(case.assessment_format).replace("_", " ").title()


def _report_facts(tenant_id: str, *, session_ids=None):
    results = serving_result_keys(tenant_id)
    retired = retired_protocol_clause(ScoreResultModel.scoring_protocol)
    query = select(
        SessionModel.id.label("session_id"), SessionModel.instrument_case_id.label("case_id"),
        ReportModel.session_id.is_not(None).label("has_report"), results.c.serving_id,
        ReportModel.score_result_id.label("embedded_id"),
        case((retired, None), else_=ScoreResultModel.overall_score).label("score"),
        retired.label("retired_score"),
        results.c.session_id.is_not(None).label("any_result"),
    ).select_from(SessionModel).outerjoin(
        ReportModel, and_(ReportModel.tenant_id == tenant_id, ReportModel.session_id == SessionModel.id),
    ).outerjoin(results, results.c.session_id == SessionModel.id).outerjoin(ScoreResultModel, and_(
        ScoreResultModel.tenant_id == tenant_id, ScoreResultModel.id == ReportModel.score_result_id,
    ))
    query = query.where(*_reportable_session_conditions(tenant_id))
    if session_ids is not None:
        query = query.where(SessionModel.id.in_(session_ids))
    facts = query.subquery()
    # Dashboard and cohorts need report integrity, but do not consume frozen cases.
    invalid = (
        (facts.c.serving_id.is_not(None) & (facts.c.serving_id.is_distinct_from(facts.c.embedded_id)))
        | (facts.c.serving_id.is_(None) & (facts.c.has_report | facts.c.any_result))
    )
    # LIMIT 1 selects a nested loop, quadratic when all reports are valid.
    with get_session_for_tenant(tenant_id) as db:
        broken_id = db.scalar(select(func.min(facts.c.session_id).label("invalid_report")).where(invalid))
    if broken_id is not None:
        scoring_repository.get_report(UUID(broken_id))
        raise RuntimeError("session_report_facts_integrity_mismatch")
    return facts


def _open_review_count(tenant_id: str) -> int:
    with get_session_for_tenant(tenant_id) as db:
        return db.scalar(select(func.count()).select_from(SessionModel).join(ReviewQueueModel, and_(
            ReviewQueueModel.tenant_id == tenant_id, ReviewQueueModel.session_id == SessionModel.id,
            ReviewQueueModel.status == "open",
        )).where(*_reportable_session_conditions(tenant_id)))


def _initials(label: str | None, fallback: str = "MS") -> str:
    cleaned = (label or "").replace("_", " ").replace("-", " ").strip()
    parts = [part for part in cleaned.split() if part]
    if not parts:
        return fallback
    return "".join(part[0] for part in parts[:2]).upper() or fallback


def _parse_datetime(value: datetime | str) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _review_status_for_session(
    session_id: UUID,
    *,
    review_queue_status: str | None = None,
    review_records: tuple[dict, dict] | None = None,
) -> str:
    human_review = review_records[0].get(session_id) if review_records is not None else store.human_reviews.get(session_id)
    if human_review is not None:
        review_status = human_review.get("review_status")
        if review_status in {"approved", "challenged", "overridden"}:
            return "review_complete"
        if review_status == "pending":
            return "in_review"
        raise ValueError(f"Unsupported human review status for session {session_id}: {review_status!r}")
    review_item = (
        review_records[1].get(session_id) if review_records is not None
        else store.review_queue.get(session_id) if review_queue_status is None else None
    )
    queue_status = review_queue_status
    if queue_status is None and review_item is not None:
        queue_status = review_item.get("status")
    if queue_status is not None:
        if queue_status == "resolved":
            return "review_complete"
        if queue_status == "open":
            return "in_review"
        raise ValueError(f"Unsupported review queue status for session {session_id}: {queue_status!r}")
    return "awaiting_review"


def _review_records(tenant_id: str, session_ids) -> tuple[dict, dict]:
    return (
        {UUID(row["session_id"]): row for row in store.human_reviews.values_where(
            HumanReviewModel.session_id.in_(session_ids), tenant_id=tenant_id,
        )},
        {UUID(row["session_id"]): row for row in store.review_queue.values_where(
            ReviewQueueModel.session_id.in_(session_ids), tenant_id=tenant_id,
        )},
    )


def _summary_for_session(session: Session) -> ReportSummary:
    report = scoring_repository.get_report(session.id)
    human_review = _human_review_for_session(session)
    if report is None:
        return ReportSummary(
            session_id=session.id,
            session_status=session.status,
            report_available=False,
            has_human_review=human_review.reviewer_id is not None or bool(human_review.notes_markdown),
            human_review_status=human_review.review_status if human_review.reviewer_id is not None else None,
            final_score_source=None,
            scoring_version_lock=None,
        )
    score = report.score_result
    override_applied = human_review.override_overall_score is not None
    public_triggers = public_score_trigger_codes(score.trigger_codes)
    return ReportSummary(
        session_id=session.id,
        session_status=session.status,
        report_available=True,
        overall_score=score.overall_score,
        dimensions=[
            ReportSummaryDimension(
                key=str(key),
                score=value,
                definition=FLUENCY_DEFINITIONS.get(str(key)),
            )
            for key, value in score.dimension_scores.items()
        ],
        needs_human_review=score.needs_human_review,
        trigger_codes=public_triggers,
        trigger_count=len(public_triggers),
        last_scored_at=score.scored_at,
        has_human_review=human_review.reviewer_id is not None or bool(human_review.notes_markdown),
        human_review_status=human_review.review_status if human_review.reviewer_id is not None else ("required" if score.needs_human_review else "clear"),
        final_score_source="human_override" if override_applied else "model",
        scoring_version_lock=ScoringVersionLock(
            scorer_version=score.scorer_version,
            rubric_version=score.rubric_version,
            task_family_version=score.task_family_version,
            model_id=score.model_id,
        ),
        score_diagnostics=report_diagnostics_from_events(
            session_repository.list_events(session.id),
            score_result_id=score.id,
        ),
        llm_usage=llm_usage_diagnostics_for_session(
            tenant_id=session.tenant_id,
            session_id=str(session.id),
        ),
    )


def _human_review_for_session(session: Session) -> HumanReviewRecord:
    payload = store.human_reviews.get(session.id)
    if payload is not None:
        return HumanReviewRecord.model_validate(payload)
    now = _now()
    return HumanReviewRecord(
        session_id=session.id,
        tenant_id=session.tenant_id,
        review_status="pending",
        notes_markdown=None,
        tags=[],
        override_overall_score=None,
        dimension_overrides={},
        reviewer_id=None,
        tool_version_at_decision=session.tool_version_at_decision,
        notice_delivered_at=session.notice_delivered_at,
        created_at=now,
        updated_at=now,
    )


def dashboard(tenant_id: str) -> EmployerDashboardResponse:
    cases = case_repository.list_cases(tenant_id)
    sessions = _reportable_sessions(tenant_id, limit=10)
    reports = scoring_repository.get_reports([session.id for session in sessions], tenant_id=tenant_id)
    reviews = _review_records(tenant_id, [str(session.id) for session in sessions])
    identities_by_session = participant_identities_by_session(tenant_id, {session.id for session in sessions})
    facts = _report_facts(tenant_id)
    with get_session_for_tenant(tenant_id) as db:
        scored_count = db.scalar(select(func.count()).select_from(facts).where(facts.c.has_report))
        in_flight = db.scalar(select(func.count()).select_from(JobRunModel).where(
            JobRunModel.tenant_id == tenant_id, JobRunModel.status.in_(("pending", "running", "retrying")),
        ))
    recent = [
        EmployerRecentSession(
            id=session.id,
            candidate_id=session.candidate_id,
            candidate_label=participant_identity_for_session(
                session,
                identities_by_session,
            ).candidate_label,
            status=session.status,
            review_status=_review_status_for_session(session.id, review_records=reviews),
            last_scored_at=reports[session.id].score_result.scored_at if session.id in reports else None,
            created_at=session.created_at,
            score_status=score_status(reports.get(session.id)),
        )
        for session in sessions
    ]
    return EmployerDashboardResponse(
        active_cases=sum(1 for item in cases if item.status != "archived"),
        awaiting_review=_open_review_count(tenant_id),
        in_flight_jobs=in_flight,
        scored_session_count=scored_count,
        recent_sessions=recent,
    )


def _submitted_review_payloads_by_session(tenant_id: str, session_ids=None) -> dict[UUID, list[dict]]:
    result: dict[UUID, list[dict]] = defaultdict(list)
    sessions = select(SessionModel.id).where(
        SessionModel.tenant_id == tenant_id, SessionModel.status != "void", SessionModel.is_preview.is_(False),
    )
    if session_ids is not None:
        sessions = sessions.where(SessionModel.id.in_(session_ids))
    for payload in store.submission_reviews.values_where(SubmissionReviewModel.session_id.in_(sessions), tenant_id=tenant_id):
        if _record_tenant_id(payload) != tenant_id:
            continue
        session_id = UUID(str(payload["session_id"]))
        result[session_id].append(payload)
    return result


def _calibration_followup_sessions(tenant_id: str):
    reviews = select(
        SubmissionReviewModel.session_id, func.count(func.distinct(SubmissionReviewModel.reviewer_id)).label("count"),
    ).where(SubmissionReviewModel.tenant_id == tenant_id, SubmissionReviewModel.reviewer_id != "").group_by(
        SubmissionReviewModel.session_id,
    ).subquery()
    return select(SessionModel.id.label("session_id")).join(AssessmentParticipantModel, and_(
        AssessmentParticipantModel.session_id == SessionModel.id,
        AssessmentParticipantModel.organization_id == tenant_id,
    )).join(AssessmentRunModel, and_(
        AssessmentRunModel.id == AssessmentParticipantModel.run_id,
        AssessmentRunModel.organization_id == AssessmentParticipantModel.organization_id,
    )).outerjoin(reviews, reviews.c.session_id == SessionModel.id).where(
        # session_id is unique on participants; this join also checks revocation.
        *_reportable_session_conditions(tenant_id)[:3],
        AssessmentParticipantModel.is_preview.is_(False), AssessmentParticipantModel.revoked_at.is_(None),
        ~select(ReviewQueueModel.session_id).where(
            ReviewQueueModel.tenant_id == tenant_id, ReviewQueueModel.status == "open",
            ReviewQueueModel.session_id == SessionModel.id,
        ).exists(),
        func.coalesce(reviews.c.count, 0) < DEFAULT_MIN_RATERS_PER_SESSION,
    )


def _assessment_calibration_followup_items(
    *, tenant_id: str, current_user_id: str | None, session_ids=None,
) -> list[EmployerReviewQueueItem]:
    eligible = _calibration_followup_sessions(tenant_id)
    if session_ids is not None:
        eligible = eligible.where(SessionModel.id.in_(session_ids))
    with get_session_for_tenant(tenant_id) as db:
        sessions = session_index(db, eligible.order_by(SessionModel.updated_at.desc()))
    by_id = {session.id: session for session in sessions}
    identities_by_session = participant_identities_by_session(tenant_id, set(by_id))
    reviews_by_session = _submitted_review_payloads_by_session(tenant_id, [str(sid) for sid in by_id])
    reports = scoring_repository.get_reports(
        set(by_id) & {sid for sid, identity in identities_by_session.items() if identity.source == "assessment"},
        tenant_id=tenant_id,
    )
    items: list[EmployerReviewQueueItem] = []
    for session_id, identity in identities_by_session.items():
        if identity.source != "assessment":
            continue
        reviews = reviews_by_session.get(session_id, [])
        reviewer_ids = {
            str(review.get("reviewer_id"))
            for review in reviews
            if review.get("reviewer_id")
        }
        if len(reviewer_ids) >= DEFAULT_MIN_RATERS_PER_SESSION:
            continue
        session = by_id.get(session_id)
        if (
            session is None
            or session.tenant_id != tenant_id
        ):
            continue
        report = reports.get(session_id)
        if report is None:
            continue
        case = _case_for_session(session)
        updated_at = max(
            (_parse_datetime(str(review["updated_at"])) for review in reviews if review.get("updated_at")),
            default=_parse_datetime(session.updated_at),
        )
        items.append(
            EmployerReviewQueueItem(
                session_id=session.id,
                candidate_id=session.candidate_id,
                candidate_label=identity.candidate_label,
                candidate_email=identity.candidate_email,
                case_id=case.id if case is not None else None,
                case_title=case.title if case is not None else None,
                category="Calibration",
                score_out_of_5=(
                    display_dimension_score(report.score_result.overall_score)
                    if report.score_result.overall_score is not None
                    else None
                ),
                flag_count=flag_count(report),
                status="calibration_followup",
                reason="Additional human rater requested for assessment calibration coverage.",
                reviewer_note=None,
                resolution=None,
                created_at=session.updated_at,
                updated_at=updated_at,
                reviewer_count=len(reviewer_ids),
                required_reviewer_count=DEFAULT_MIN_RATERS_PER_SESSION,
                current_user_has_reviewed=current_user_id in reviewer_ids if current_user_id is not None else False,
                score_status=score_status(report),
            )
        )
    return sorted(items, key=lambda item: item.session_id)


def review_queue(tenant_id: str, current_user_id: str | None = None, *, session_ids=None) -> EmployerReviewQueueResponse:
    records = _open_review_queue_records(tenant_id, session_ids)
    records.sort(key=lambda record: record[1].id)
    selected_ids = {session.id for _, session in records}
    identities_by_session = participant_identities_by_session(tenant_id, selected_ids)
    reports = scoring_repository.get_reports(selected_ids, tenant_id=tenant_id)
    items: list[EmployerReviewQueueItem] = []
    for payload, session in records:
        report = reports.get(session.id)
        case = _case_for_session(session)
        score_out_of_5 = (
            display_dimension_score(report.score_result.overall_score)
            if report is not None and report.score_result.overall_score is not None
            else None
        )
        identity = participant_identity_for_session(session, identities_by_session)
        items.append(
            EmployerReviewQueueItem(
                session_id=session.id,
                candidate_id=session.candidate_id,
                candidate_label=identity.candidate_label,
                candidate_email=identity.candidate_email,
                case_id=case.id if case is not None else None,
                case_title=case.title if case is not None else None,
                category=_category_for_case(case),
                score_out_of_5=score_out_of_5,
                flag_count=flag_count(report),
                status=str(payload.get("status", "open")),
                reason=str(payload.get("reason", "")),
                reviewer_note=payload.get("reviewer_note"),
                resolution=payload.get("resolution"),
                created_at=payload["created_at"],
                updated_at=payload["updated_at"],
                score_status=score_status(report),
            )
        )
    items.extend(
        _assessment_calibration_followup_items(
            tenant_id=tenant_id,
            session_ids=session_ids,
            current_user_id=current_user_id,
        )
    )
    return EmployerReviewQueueResponse(items=sorted(items, key=lambda item: item.updated_at, reverse=True))


def submission_navigation(tenant_id: str, session_id: UUID):
    eligible = _calibration_followup_sessions(tenant_id)
    identities = staff_review_queries.assessment_identity_sessions(tenant_id, eligible)
    followup_ids = select(text("session_id")).select_from(identities).where(
        text("session_id IN (SELECT session_id FROM identity_eligible)"),
    )
    open_ids = select(ReviewQueueModel.session_id).where(
        ReviewQueueModel.tenant_id == tenant_id, ReviewQueueModel.status == "open",
    )
    facts = _report_facts(tenant_id, session_ids=open_ids.union(followup_ids))
    facts = select(facts.c.session_id, facts.c.has_report).cte("queue_facts")
    query = staff_review_queries.statistics_query(identities, """
        WITH review_times AS (
            SELECT session_id, max(updated_at) AS updated_at FROM submission_reviews
            WHERE tenant_id = :queue_tenant GROUP BY session_id
        ), queue AS (
            SELECT session_id, updated_at, 0 AS source
            FROM review_queue WHERE tenant_id = :queue_tenant AND status = 'open'
              AND session_id IN (SELECT session_id FROM queue_facts)
            UNION ALL
            SELECT identities.session_id, coalesce(reviews.updated_at, sessions.updated_at), 1
            FROM identity_sessions identities
            JOIN sessions ON sessions.id = identities.session_id AND sessions.tenant_id = :queue_tenant
            JOIN queue_facts facts ON facts.session_id = identities.session_id AND facts.has_report
            LEFT JOIN review_times reviews ON reviews.session_id = identities.session_id
            WHERE identities.session_id IN (SELECT session_id FROM identity_eligible)
        ), neighbors AS (
            SELECT session_id, row_number() OVER ordered AS position, count(*) OVER () AS total,
                   lag(session_id) OVER ordered AS previous, lead(session_id) OVER ordered AS next
            FROM queue WINDOW ordered AS (ORDER BY updated_at DESC, source, session_id)
        )
        SELECT * FROM neighbors WHERE session_id = :navigation_session
    """, queue_tenant=tenant_id, navigation_session=str(session_id)).add_cte(facts)
    with get_session_for_tenant(tenant_id) as db:
        return db.execute(query).mappings().first()


def candidates_index(tenant_id: str) -> EmployerCandidateListResponse:
    sessions = _reportable_sessions(tenant_id)
    session_ids = select(SessionModel.id).where(*_reportable_session_conditions(tenant_id))
    identities_by_session = participant_identities_by_session(tenant_id, session_ids)
    reviews = _review_records(tenant_id, session_ids)
    assessment_runs = _assessment_run_by_id(tenant_id)
    grouped: dict[str, EmployerCandidateRow] = {}
    for session in sorted(
        sessions,
        key=lambda item: item.updated_at,
        reverse=True,
    ):
        identity = participant_identity_for_session(session, identities_by_session)
        email = identity.candidate_email
        key = (email or session.candidate_id).lower()
        run_id = identity.run_id if identity.source == "assessment" else None
        run = assessment_runs.get(run_id) if run_id is not None else None
        case = _case_for_session(session)
        existing = grouped.get(key)
        if existing is None:
            grouped[key] = EmployerCandidateRow(
                id=key,
                candidate_id=session.candidate_id,
                candidate_label=identity.candidate_label,
                candidate_email=email,
                session_count=1,
                review_status=_review_status_for_session(session.id, review_records=reviews),
                recent_session_id=session.id,
                recent_case_id=case.id if case is not None else None,
                recent_case_title=case.title if case is not None else None,
                recent_assessment_run_id=run_id,
                recent_assessment_run_title=str(run["title"]) if run is not None else None,
                last_activity=session.updated_at,
            )
            continue
        grouped[key] = existing.model_copy(
            update={
                "session_count": existing.session_count + 1,
            }
        )
    items = sorted(grouped.values(), key=lambda item: item.last_activity, reverse=True)
    return EmployerCandidateListResponse(items=items, total=len(items), truncated=False)


def _report_attempt_2_delta_computed(session: Session) -> bool:
    source_session_id = session.policy.get("source_session_id") if isinstance(session.policy, dict) else None
    if not source_session_id:
        return False
    try:
        prior_session_id = UUID(str(source_session_id))
    except ValueError:
        return False
    current_report = scoring_repository.get_report(session.id)
    prior_report = report_unless_retired(prior_session_id)
    if current_report is None or prior_report is None:
        return False
    return bool(
        set(current_report.score_result.dimension_scores)
        & set(prior_report.score_result.dimension_scores)
    )


def _submitted_workspace_deliverable_rows(
    session: Session,
) -> list[tuple[dict, dict]] | None:
    submitted_event = next(
        (
            event
            for event in reversed(session_repository.list_events(session.id))
            if event.get("event_type") == "session_submitted"
            and event.get("actor") == "system"
            and isinstance(event.get("payload"), dict)
            and event["payload"].get("source") == "candidate_submit"
        ),
        None,
    )
    if submitted_event is None:
        return None
    payload = submitted_event.get("payload")
    snapshot = payload.get("workspace_deliverables") if isinstance(payload, dict) else None
    if not isinstance(snapshot, list) or not snapshot:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Workspace submission evidence is unavailable",
        )

    rows: list[tuple[dict, dict]] = []
    seen_artifact_ids: set[str] = set()
    for item in snapshot:
        if not isinstance(item, dict):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Workspace submission evidence is unavailable",
            )
        artifact_id = item.get("artifact_id")
        revision_id = item.get("revision_id")
        content_hash = item.get("content_hash")
        if not all(
            isinstance(value, str) and value
            for value in (artifact_id, revision_id, content_hash)
        ) or artifact_id in seen_artifact_ids:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Workspace submission evidence is unavailable",
            )
        try:
            artifact = workspace_service.get_artifact(artifact_id)
            revision = workspace_service.get_revision(revision_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Workspace submission evidence is unavailable",
            ) from exc
        if (
            str(artifact.get("session_id")) != str(session.id)
            or str(artifact.get("tenant_id")) != session.tenant_id
            or str(revision.get("session_id")) != str(session.id)
            or str(revision.get("artifact_id")) != artifact_id
            or revision.get("content_hash") != content_hash
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Workspace submission evidence is unavailable",
            )
        seen_artifact_ids.add(artifact_id)
        rows.append((artifact, revision))
    return rows


def _report_deliverables(session: Session) -> list[Deliverable]:
    if not is_cowork_workspace_session(session.policy):
        return [Deliverable.model_validate(item) for item in list_session_deliverables(session.id)]

    submitted_rows = _submitted_workspace_deliverable_rows(session)
    if submitted_rows is None:
        selected_artifact_ids = {
            str(row["selected_artifact_id"])
            for row in cowork_deliverable_progress(
                session.instrument_snapshot,
                session_id=str(session.id),
                tenant_id=session.tenant_id,
            )
            if row["selected_artifact_id"] is not None
        }
        submitted_rows = [
            (artifact, artifact["latest_revision"])
            for artifact in workspace_service.list_artifacts(str(session.id))
            if artifact.get("status") == "active"
            and str(artifact.get("artifact_id")) in selected_artifact_ids
            and isinstance(artifact.get("latest_revision"), dict)
        ]

    deliverables: list[Deliverable] = []
    for artifact, revision in submitted_rows:
        content = revision.get("content")
        raw_content_retained = content is not None and revision.get("content_purged_at") is None
        content_markdown, content_json, content_html, deck_unrenderable = (
            resolve_format(artifact, revision).employer_view(content)
            if raw_content_retained else ("", {}, None, False)
        )
        title = str(artifact.get("title") or "deliverable")
        artifact_type = str(artifact.get("artifact_type") or "report").lower()
        title_key = re.sub(r"[^a-z0-9]+", "_", Path(title).stem.lower()).strip("_")
        deliverable_type = (
            "slides_file"
            if artifact_type in {"ppt", "pptx", "slides_file"}
            else "slides"
            if artifact_type == "slides"
            else title_key or "report"
        )
        metadata = revision.get("metadata")
        artifact_manifest = dict(metadata) if isinstance(metadata, dict) else {}
        artifact_manifest.update(
            {
                "source": "candidate_workspace",
                "artifact_id": str(artifact["artifact_id"]),
                "artifact_type": artifact_type,
                "title": title,
            }
        )
        deliverables.append(
            Deliverable(
                id=artifact["artifact_id"],
                session_id=session.id,
                deliverable_type=deliverable_type,
                content_markdown=content_markdown,
                deck_unrenderable=deck_unrenderable,
                content_html=content_html,
                content_json=content_json,
                raw_content_retained=raw_content_retained,
                artifact_manifest=artifact_manifest,
                status=(
                    "submitted"
                    if session.status in {"submitted", "scored"}
                    else "draft"
                ),
                created_at=artifact["created_at"],
                updated_at=revision["created_at"],
            )
        )
    return deliverables


def report_detail(tenant_id: str, session_id: UUID) -> EmployerReportDetailResponse:
    session = session_repository.get_session(session_id)
    if (
        session is None
        or session.tenant_id != tenant_id
        or session.status == "void"
        or session.is_preview
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found")
    stored_report = scoring_repository.get_report(session_id)
    report = public_report(stored_report) if stored_report is not None else None
    summary = _summary_for_session(session)
    events = session_repository.list_events(session_id)
    diagnostics = report_diagnostics_from_events(
        events,
        score_result_id=stored_report.score_result.id if stored_report is not None else None,
    )
    evidence = build_pro_intake_evidence_map(
        events,
        final_response=session.final_response,
        workspace_artifacts=workspace_service.list_artifacts(str(session_id)),
        attempt_2_delta_computed=_report_attempt_2_delta_computed(session),
    )
    deliverables = _report_deliverables(session)
    gap_dimension_keys = sorted(
        {
            diagnostic.dimension_key
            for diagnostic in diagnostics
            if diagnostic.dimension_key is not None
        }
    )
    evidence_summary = EmployerReportEvidenceSummary(
        deliverable_count=len(deliverables),
        artifact_open_count=evidence["artifact_open_count"],
        prompt_count=evidence["prompt_count"],
        assistant_message_count=evidence["assistant_message_count"],
        assistant_action_count=evidence["assistant_action_count"],
        edit_after_ai_response_count=evidence["edit_after_ai_response_count"],
        checks_log_count=evidence["checks_log_count"],
        claim_audit_count=evidence["claim_audit_count"],
        final_output_count=evidence["final_output_count"],
        attempt_2_delta_count=evidence["attempt_2_delta_count"],
        ai_trace_count=(
            evidence["prompt_count"]
            + evidence["assistant_action_count"]
            + evidence["edit_after_ai_response_count"]
        ),
        revision_count=(
            evidence["edit_after_ai_response_count"]
            + evidence["changeset_applied_count"]
        ),
        checkpoint_evidence_count=(
            evidence["checks_log_count"]
            + evidence["edit_after_ai_response_count"]
            + evidence["final_output_count"]
        ),
        score_evidence_gap_count=len(diagnostics),
        score_evidence_gap_dimension_keys=gap_dimension_keys,
        score_status=(
            "not_scored"
            if stored_report is None
            else "provisional_review_required"
            if diagnostics
            else "supported"
        ),
    )
    return EmployerReportDetailResponse(
        session=session,
        summary=summary,
        report=report,
        human_review=_human_review_for_session(session),
        evidence_summary=evidence_summary,
        deliverables=deliverables,
    )


def _cohort_counts(tenant_id: str) -> dict[str, tuple[int, int, int]]:
    eligible = select(AssessmentParticipantModel.session_id).where(
        AssessmentParticipantModel.organization_id == tenant_id,
        AssessmentParticipantModel.is_preview.is_(False), AssessmentParticipantModel.revoked_at.is_(None),
        AssessmentParticipantModel.run_id.is_not(None),
    )
    _report_facts(tenant_id, session_ids=eligible)
    with get_session_for_tenant(tenant_id) as db:
        rows = db.execute(text("""
            WITH active AS (
                SELECT p.run_id, coalesce(nullif(p.attempt_group_id, ''), 'participant:' || p.id) AS group_id,
                       p.attempt_group_id, coalesce(p.attempt_index, 1) AS attempt_index,
                       json_array_length(r.attempt_keys) AS required_count,
                       (s.id IS NOT NULL AND reports.session_id IS NOT NULL) AS scored
                FROM assessment_participants p
                JOIN assessment_runs r ON r.tenant_id = :tenant AND r.id = p.run_id
                LEFT JOIN sessions s ON s.tenant_id = :tenant AND s.id = p.session_id
                                      AND s.status != 'void' AND NOT s.is_preview
                LEFT JOIN reports ON reports.tenant_id = :tenant AND reports.session_id = s.id
                WHERE p.tenant_id = :tenant AND NOT p.is_preview AND p.revoked_at IS NULL
            ), groups AS (
                SELECT run_id, group_id, attempt_group_id, required_count,
                       array_agg(attempt_index) AS active_indexes,
                       array_agg(attempt_index) FILTER (WHERE scored) AS scored_indexes,
                       count(*) FILTER (WHERE scored) AS scored_submissions
                FROM active GROUP BY run_id, group_id, attempt_group_id, required_count
            ), revoked AS (
                SELECT attempt_group_id, array_agg(attempt_index) AS indexes
                FROM assessment_participants
                WHERE tenant_id = :tenant AND NOT is_preview AND revoked_at IS NOT NULL
                      AND attempt_group_id IS NOT NULL AND attempt_group_id != ''
                GROUP BY attempt_group_id
            )
            SELECT g.run_id, count(*), count(*) FILTER (WHERE NOT EXISTS (
                SELECT 1 FROM generate_series(1, g.required_count) AS required(i)
                WHERE NOT coalesce(i = ANY(g.scored_indexes), false)
                  AND NOT (coalesce(i = ANY(revoked.indexes), false) AND NOT i = ANY(g.active_indexes))
            )), sum(g.scored_submissions)
            FROM groups g LEFT JOIN revoked ON revoked.attempt_group_id = g.attempt_group_id
            GROUP BY g.run_id
        """), {"tenant": tenant_id})
        return {run_id: (candidates, scored, int(submissions)) for run_id, candidates, scored, submissions in rows}


def cohorts_dashboard(tenant_id: str) -> EmployerCohortDashboardResponse:
    organization = get_organization(tenant_id)
    assessment_runs = _assessment_run_by_id(tenant_id)
    counts = _cohort_counts(tenant_id)
    rows: list[EmployerCohortRow] = []
    created_at_by_run: dict[UUID, datetime] = {}
    scored_submissions = 0
    for run_id, payload in assessment_runs.items():
        candidates, scored_groups, submissions = counts.get(str(run_id), (0, 0, 0))
        scored_submissions += submissions
        stage = ("closed" if payload["status"] == "closed" else "authoring" if not candidates
                 else "calibrating" if scored_groups == candidates else "scoring")
        created_at_by_run[run_id] = _parse_datetime(payload["created_at"])
        rows.append(
            EmployerCohortRow(
                id=run_id,
                role_label=str(payload["title"]),
                stage=stage,
                candidates=candidates,
                scored=scored_groups,
                flag="archived" if stage == "closed" else None,
                owner_initials=_initials(
                    str(payload.get("created_by") or organization.name),
                    fallback="MS",
                ),
                destination_path=f"/assessments?run={run_id}",
            )
        )

    rows.sort(
        key=lambda item: created_at_by_run[item.id],
        reverse=True,
    )
    pending_review = _open_review_count(tenant_id)
    active_rows = [row for row in rows if row.stage != "closed"]
    stats = [
        EmployerCohortDashStat(
            label="In flight",
            value=str(len(active_rows)),
            sub=f"{sum(1 for row in rows if row.stage == 'scoring')} scoring · {sum(1 for row in rows if row.stage == 'closed')} closed",
        ),
        EmployerCohortDashStat(
            label="Scored submissions",
            value=str(scored_submissions),
            sub="reports available",
        ),
        EmployerCohortDashStat(
            label="Pending review",
            value=str(pending_review),
            sub="open reviewer queue",
        ),
    ]
    return EmployerCohortDashboardResponse(
        workspace_label=organization.name,
        workspace_initial=_initials(organization.name, fallback="M")[:1],
        stats=stats,
        cohorts=rows,
        last_refresh_label=f"Last refresh: {_now().strftime('%H:%M')} · API live",
    )
