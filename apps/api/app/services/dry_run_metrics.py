"""Dry-run metrics aggregator.

Build one flat CSV row per eligible session in the tenant. Skip preview and
void sessions. Include AEDT audit fields, counts of stored evidence-gap
events, and stored scoring, review, and appeal outcomes.

The flat CSV opens directly in a spreadsheet and feeds the evidence memo.
Keep session-level rows within one tenant. Use identifiers as stored.
The endpoint allows admins and hiring staff and audits each download.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select

from app.db.router import get_session_for_tenant
from app.models.entities import AppealRequestModel, HumanReviewModel
from app.models.events import EventLogModel
from app.models.sessions import SessionModel
from app.schemas.contracts import ScoreResult
from app.schemas.score_protocols import SCORING_PROTOCOL_RETIRED, is_retired_protocol, stored_scoring_protocol
from app.services.exporting import assert_export_headers_safe
from app.services.instrument_snapshot import score_template_id_from_snapshot
from app.repositories.runtime import session_repository
from app.repositories.store import store


_SNAPSHOT_BATCH = 50
# Keep the stored evidence-gap event types with the metric that counts them.
_EVIDENCE_GAP_EVENT_TYPES: frozenset[str] = frozenset(
    {"score_evidence_gap", "score_evidence_signals_missing"}
)


@dataclass(frozen=True)
class DryRunSessionMetrics:
    """One row per session — the unit of analysis for the evidence memo."""

    session_id: UUID
    candidate_id: str
    task_family_id: UUID
    template_id: str | None
    status: str
    created_at: datetime
    updated_at: datetime
    tool_version_at_decision: str | None
    notice_delivered_at: datetime | None
    notice_to_decision_minutes: float | None
    score_evidence_gap_count: int
    has_score: bool
    overall_score: float | None
    # No model confidence column: employer roles download this CSV (DESIGN.md §7).
    has_human_review: bool
    has_appeal: bool
    # L539: a retired stored score keeps has_score, leaves its score columns empty and sets this.
    score_status: str | None = None


_CSV_HEADER: tuple[str, ...] = (
    "session_id",
    "candidate_id",
    "task_family_id",
    "template_id",
    "status",
    "created_at",
    "updated_at",
    "tool_version_at_decision",
    "notice_delivered_at",
    "notice_to_decision_minutes",
    "score_evidence_gap_count",
    "has_score",
    "overall_score",
    "has_human_review",
    "has_appeal",
    "score_status",
)


def _template_ids(db, tenant_id: str, session_ids: Collection[str]) -> dict[str, str | None]:
    """Read in batches: each snapshot holds the whole scenario, about 600 KB in memory."""
    rows = db.execute(
        select(SessionModel.id, SessionModel.instrument_snapshot)
        .where(SessionModel.tenant_id == tenant_id)
        .execution_options(yield_per=_SNAPSHOT_BATCH)
    )
    return {session_id: score_template_id_from_snapshot(snapshot, requested_template_id=None)
            for session_id, snapshot in rows if session_id in session_ids}


def _notice_to_decision_minutes(created_at: datetime, notice_delivered_at: datetime | None) -> float | None:
    if notice_delivered_at is None:
        return None
    delta = notice_delivered_at - created_at
    return round(delta.total_seconds() / 60.0, 3)


def compute_session_metrics(
    tenant_id: str,
) -> list[DryRunSessionMetrics]:
    """Build one DryRunSessionMetrics per session for the tenant.
    """
    # Read the sessions first: a score that commits later must not leave a scored session without its score.
    sessions = {
        str(session.id): session for session in session_repository.list_session_rows(tenant_id)
        if session.status != "void" and not session.is_preview
    }
    # None marks a retired score.
    scores: dict[str, ScoreResult | None] = {
        key: None if is_retired_protocol(stored_scoring_protocol(payload)) else ScoreResult.model_validate(payload)
        for key, payload in store.current_score_results(set(sessions), tenant_id=tenant_id)
    }
    with get_session_for_tenant(tenant_id) as db:
        template_ids = _template_ids(db, tenant_id, sessions.keys())
        gap_counts = {session_id: count for session_id, count in db.execute(
            select(EventLogModel.session_id, func.count()).where(
                EventLogModel.tenant_id == tenant_id, EventLogModel.event_type.in_(_EVIDENCE_GAP_EVENT_TYPES),
            ).group_by(EventLogModel.session_id))}
        reviewed = set(db.scalars(select(HumanReviewModel.session_id).where(HumanReviewModel.tenant_id == tenant_id)))
        appealed = set(db.scalars(select(AppealRequestModel.session_id).where(AppealRequestModel.tenant_id == tenant_id)))

    rows: list[DryRunSessionMetrics] = []
    for key, session in sessions.items():
        score = scores.get(key)
        rows.append(
            DryRunSessionMetrics(
                session_id=session.id,
                candidate_id=session.candidate_id,
                task_family_id=session.task_family_id,
                template_id=template_ids.get(key),
                status=session.status,
                created_at=session.created_at,
                updated_at=session.updated_at,
                tool_version_at_decision=session.tool_version_at_decision,
                notice_delivered_at=session.notice_delivered_at,
                notice_to_decision_minutes=_notice_to_decision_minutes(
                    session.created_at, session.notice_delivered_at
                ),
                score_evidence_gap_count=gap_counts.get(key, 0),
                has_score=key in scores,
                overall_score=score.overall_score if score is not None else None,
                has_human_review=key in reviewed,
                has_appeal=key in appealed,
                score_status=SCORING_PROTOCOL_RETIRED if key in scores and score is None else None,
            )
        )
    rows.sort(key=lambda row: row.created_at, reverse=True)
    return rows


def _format_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        # csv.writer renders True/False without ambiguity; force lower-case for spreadsheet compatibility.
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    return str(value)


def metrics_to_csv(rows: list[DryRunSessionMetrics]) -> str:
    """Serialize the metrics rows to a CSV string with a stable header order.

    Stable header order matters because the dry-run evidence memo
    references column names directly. New columns must be appended to
    ``_CSV_HEADER`` rather than inserted in the middle.
    """

    assert_export_headers_safe(_CSV_HEADER)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(_CSV_HEADER)
    for row in rows:
        writer.writerow(_format_value(getattr(row, column)) for column in _CSV_HEADER)
    return buffer.getvalue()
