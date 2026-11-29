from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.schemas.cases import CaseSpec, Rubric
from app.schemas.contracts import ScoreResult
from app.schemas.sessions import Session
from app.db import analytics_outbox
from app.core.analytics_events import _safe_emit


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _case_key_and_version(session: Session) -> tuple[str, str]:
    from app.services.instrument_snapshot import (
        InstrumentSnapshotError,
        require_instrument_snapshot,
    )

    instrument = require_instrument_snapshot(session.instrument_snapshot)
    case_payload = instrument.get("case")
    if not isinstance(case_payload, dict):
        raise InstrumentSnapshotError(
            "session_instrument_snapshot_malformed:case"
        )
    try:
        case = CaseSpec.model_validate(case_payload)
    except ValueError as exc:
        raise InstrumentSnapshotError(
            "session_instrument_snapshot_malformed:case"
        ) from exc
    if case.tenant_id != session.tenant_id:
        raise InstrumentSnapshotError(
            "session_instrument_snapshot_tenant_mismatch:case"
        )
    return case.simulator_template_id or f"case:{case.id}", case.version


def _duration_seconds(session: Session) -> int | None:
    created_at = session.created_at
    if created_at is None:
        return None
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    return max(0, int((_now() - created_at).total_seconds()))


def emit_session_submitted(session: Session) -> None:
    case_key, case_version = _case_key_and_version(session)

    def _emit() -> None:
        analytics_outbox.emit_session_submission(
            tenant_id=session.tenant_id,
            candidate_id=session.candidate_id,
            case_key=case_key,
            case_version=case_version,
            duration_seconds=_duration_seconds(session),
        )

    _safe_emit("session_submitted", _emit)


def emit_score_completed(
    *,
    session: Session,
    score_result: ScoreResult,
    rubric: Rubric,
    rubric_owner_tenant_id: str | None,
) -> None:
    def _emit() -> None:
        analytics_outbox.emit_score_completion(
            tenant_id=session.tenant_id,
            candidate_id=session.candidate_id,
            scorer_version=score_result.scorer_version,
            rubric_record_id=str(rubric.id),
            rubric_version=score_result.rubric_version,
            rubric_owner_kind=(
                "tenant" if rubric_owner_tenant_id is not None else "global"
            ),
            overall_score=score_result.overall_score,
            needs_human_review=score_result.needs_human_review,
        )

    _safe_emit("score_completed", _emit)


def _override_direction(session_id: Any, override_overall_score: float | None) -> str:
    if override_overall_score is None:
        return "flat"
    from app.repositories.runtime import scoring_repository

    score = scoring_repository.get_score(session_id)
    if score is None or score.overall_score is None:
        return "flat"
    if override_overall_score > score.overall_score:
        return "up"
    if override_overall_score < score.overall_score:
        return "down"
    return "flat"


def emit_human_review_override(
    *,
    session: Session,
    override_overall_score: float | None,
    dimension_overrides: dict[str, float],
) -> None:
    if override_overall_score is None and not dimension_overrides:
        return
    direction = _override_direction(session.id, override_overall_score)
    dimension_count = len(dimension_overrides)

    def _emit() -> None:
        analytics_outbox.emit_review_override(
            tenant_id=session.tenant_id,
            candidate_id=session.candidate_id,
            override_direction=direction,
            dimension_count=dimension_count,
        )

    _safe_emit("human_review_override", _emit)
