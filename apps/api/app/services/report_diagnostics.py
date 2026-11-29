from __future__ import annotations

from typing import Any, Iterable
from uuid import UUID

from app.schemas.contracts import ReportDiagnostic

REPORT_DIAGNOSTIC_EVENT_TYPES = {
    "score_evidence_gap",
    "score_evidence_signals_missing",
}


def report_diagnostics_from_events(
    events: Iterable[dict[str, Any]],
    *,
    score_result_id: UUID | str | None = None,
) -> list[ReportDiagnostic]:
    expected_score_result_id = str(score_result_id) if score_result_id is not None else None
    diagnostics: list[ReportDiagnostic] = []
    for event in events:
        event_type = event.get("event_type")
        if event_type not in REPORT_DIAGNOSTIC_EVENT_TYPES:
            continue
        payload = event.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        raw_score_result_id = payload.get("score_result_id")
        if (
            expected_score_result_id is not None
            and raw_score_result_id is not None
            and str(raw_score_result_id) != expected_score_result_id
        ):
            continue
        raw_expected = payload.get("expected_evidence_event_types")
        expected = [
            str(item)
            for item in (raw_expected if isinstance(raw_expected, list) else [])
            if str(item).strip()
        ]
        diagnostics.append(
            ReportDiagnostic(
                event_type=str(event_type),
                severity=str(payload.get("severity") or "warning"),
                dimension_key=str(payload["dimension_key"]) if payload.get("dimension_key") is not None else None,
                message=str(payload.get("message") or "Score diagnostic was emitted without a message."),
                expected_evidence_event_types=expected,
                source=str(payload.get("source") or "unknown"),
            )
        )
    return diagnostics
