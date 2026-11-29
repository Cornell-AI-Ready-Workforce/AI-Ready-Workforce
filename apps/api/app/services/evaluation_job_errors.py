"""Ordered evaluation error classification, permanence, and safe diagnostic rules."""

from __future__ import annotations

from typing import Any

from app.services.scoring import EvaluatorSchemaInvalid, ScoringEvidenceOverflow


def _scoring_error_detail(exc: Exception) -> list[str]:
    parts: list[str] = []
    if isinstance(exc, ScoringEvidenceOverflow):
        kept, dropped = exc.counts.get("kept"), exc.counts.get("dropped")
        if all(type(value) is int and value >= 0 for value in (kept, dropped)):
            parts.append(f"evidence_window_overflow:kept={kept},dropped={dropped}")
    return parts


def _classify_scoring_error(exc: Exception) -> str | None:
    from app.services.jobs import ERROR_CODE_EVALUATOR_SCHEMA_INVALID

    if isinstance(exc, ScoringEvidenceOverflow):
        return "scoring_evidence_overflow"
    if isinstance(exc, EvaluatorSchemaInvalid):
        return ERROR_CODE_EVALUATOR_SCHEMA_INVALID
    return None


def _segments_permanent_error(error_code: str, _error_detail: str, _request_payload: dict[str, Any] | None) -> bool | None:
    from app.services.jobs import ERROR_CODE_VALIDATION

    return False if error_code == ERROR_CODE_VALIDATION else None
