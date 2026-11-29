from __future__ import annotations

from app.projections.stream import StreamSlice, StreamSliceError, validate_stream_slice
from app.schemas.cases import CaseSpec
from app.schemas.contracts import EmployerSessionView, ScoreResult
from app.schemas.sessions import Session
from app.services.participant_identity import IDENTITY_UNAVAILABLE_LABEL
from app.services.public_scores import public_score_trigger_codes


def employer_session_view(
    stream: StreamSlice,
    *,
    session: Session,
    score_result: ScoreResult | None,
    review_status: str,
    participant: dict | None = None,
    case: CaseSpec | None = None,
) -> EmployerSessionView:
    validate_stream_slice(stream)
    if str(session.id) != stream.session_id or session.tenant_id != stream.tenant_id:
        raise StreamSliceError("session_stream_mismatch")
    if score_result is not None and str(score_result.session_id) != stream.session_id:
        raise StreamSliceError("score_result_stream_mismatch")
    if case is not None and case.tenant_id != stream.tenant_id:
        raise StreamSliceError("case_stream_mismatch")
    if review_status not in {"awaiting_review", "in_review", "review_complete"}:
        raise StreamSliceError("invalid_review_status")

    resolved_participant = (
        participant
        if participant is not None and participant.get("identity_resolved") is True
        else None
    )
    participant_label = (
        resolved_participant.get("participant_label")
        if resolved_participant is not None
        else None
    )
    participant_email = (
        resolved_participant.get("participant_email")
        if resolved_participant is not None
        else None
    )
    candidate_label = (
        str(participant_label).strip()
        if isinstance(participant_label, str) and participant_label.strip()
        else IDENTITY_UNAVAILABLE_LABEL
    )
    candidate_email = (
        str(participant_email).strip()
        if isinstance(participant_email, str) and participant_email.strip()
        else None
    )
    category = str(case.assessment_format).replace("_", " ").title() if case is not None else None
    return EmployerSessionView(
        session_id=session.id,
        tenant_id=stream.tenant_id,
        candidate_id=session.candidate_id,
        candidate_label=candidate_label,
        candidate_email=candidate_email,
        case_id=case.id if case is not None else None,
        case_title=case.title if case is not None else None,
        category=category,
        session_status=session.status,
        report_available=score_result is not None,
        score=(
            round(score_result.overall_score * 100)
            if score_result is not None and score_result.overall_score is not None
            else None
        ),
        review_status=review_status,
        needs_human_review=score_result.needs_human_review if score_result is not None else None,
        trigger_count=(
            len(public_score_trigger_codes(score_result.trigger_codes))
            if score_result is not None
            else 0
        ),
        last_scored_at=score_result.scored_at if score_result is not None else None,
    )
