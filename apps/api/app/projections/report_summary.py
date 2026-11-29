from __future__ import annotations

from app.projections.stream import StreamSlice, StreamSliceError, validate_stream_slice
from app.schemas.contracts import Interpretation, Report, ScoreResult
from app.schemas.sessions import Session


def report_summary(
    stream: StreamSlice,
    *,
    session: Session,
    score_result: ScoreResult,
    interpretation: Interpretation,
) -> Report:
    validate_stream_slice(stream)
    if str(session.id) != stream.session_id or session.tenant_id != stream.tenant_id:
        raise StreamSliceError("session_stream_mismatch")
    if str(score_result.session_id) != stream.session_id:
        raise StreamSliceError("score_result_stream_mismatch")
    return Report(
        session_id=session.id,
        score_result=score_result,
        interpretation=interpretation,
    )
