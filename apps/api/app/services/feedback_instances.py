"""Candidate display observations for server-issued feedback instances."""

from collections.abc import Callable
from datetime import datetime, timezone
import hashlib
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select

from app.events import content_reference
from app.db.router import get_session_for_tenant
from app.models.events import EventLogModel
from app.services.raw_content_retention import read_feedback_content
from app.repositories.feedback_content import retain_feedback_content
from app.services.feedback_assistant import FEEDBACK_COPY_VERSION
from app.schemas.contracts import ScoreResult
from app.schemas.score_protocols import refuse_retired_protocol, stored_scoring_protocol

from app.services.candidate_session_access import require_candidate_write_access
from app.repositories.runtime import session_repository


class _AlreadyDisplayed(Exception):
    pass


def record_feedback_instance_displayed(
    *,
    session_id: UUID,
    instance_id: UUID,
    tenant_id: str,
    candidate_id: str,
    outcome: str,
    failure_code: str | None,
) -> None:
    session = session_repository.get_session(session_id)
    if session is None or session.tenant_id != tenant_id or session.candidate_id != candidate_id:
        raise HTTPException(status_code=404, detail="session not found")
    require_candidate_write_access(session)

    def guard(events: list[dict]) -> None:
        served = next((
            event["payload"] for event in events
            if event["event_type"] == "feedback_instance_served"
            and event["payload"].get("instance_id") == str(instance_id)
        ), None)
        if served is None:
            raise HTTPException(status_code=404, detail="feedback instance not found")
        if any(
            event["event_type"] == "feedback_instance_displayed"
            and event["payload"].get("instance_id") == str(instance_id)
            and event["payload"].get("outcome") == outcome
            for event in events
        ):
            raise _AlreadyDisplayed
        if "line_counts" in served:
            counts = served["line_counts"] if outcome == "displayed" else {}
            payload["line_counts"] = counts
            payload["written_feedback_delivered"] = any(
                row["praise"] or row["tips"] for row in counts.values()
            )
            if outcome == "displayed" and not payload["written_feedback_delivered"]:
                payload["written_feedback_reason"] = served["empty_reason"]

    payload = {
        "instance_id": str(instance_id),
        "displayed_at": datetime.now(timezone.utc).isoformat(),
        "outcome": outcome,
    }
    if failure_code is not None:
        payload["failure_code"] = failure_code
    try:
        session_repository.append_events(
            session_id,
            [{"event_type": "feedback_instance_displayed", "payload": payload}],
            producer="session_ingest",
            guard=guard,
        )
    except _AlreadyDisplayed:
        pass


def first_served_feedback(*, tenant_id: str, session_id: UUID, db: Any = None) -> tuple[dict, dict] | None:
    """Read the actual treatment independently of the current report or renderer."""
    if db is None:
        with get_session_for_tenant(tenant_id) as connection:
            return first_served_feedback(tenant_id=tenant_id, session_id=session_id, db=connection)
    event = db.scalar(
        select(EventLogModel)
        .where(
            EventLogModel.tenant_id == tenant_id,
            EventLogModel.session_id == str(session_id),
            EventLogModel.event_type == "feedback_instance_served",
        )
        .order_by(EventLogModel.stream_position)
        .limit(1)
    )
    if event is None:
        return None
    payload = event.payload
    content = read_feedback_content(tenant_id=tenant_id, session_id=str(session_id), instance_id=payload["instance_id"], db=db)
    if content is None:
        raise HTTPException(status_code=410, detail="feedback_instance_content_unavailable")
    # L539: a debrief without a scoring_protocol key reads as unset; a retired one raises ScoringProtocolRetiredError.
    refuse_retired_protocol(stored_scoring_protocol(content["debrief"]))
    if hashlib.sha256(content["text"].encode()).hexdigest() != payload["content_sha256"]:
        raise RuntimeError("feedback_instance_content_hash_mismatch")
    return payload, content


def serve_feedback_instance(
    *, session_id: UUID, tenant_id: str, score: ScoreResult, feedback_condition: str, content: dict,
    session_guard: Callable[[Any, list[dict]], None] | None = None, fence: Callable[[Any], None] | None = None,
) -> tuple[str, dict]:
    """First write wins. ``session_guard`` sees the locked session row and its events before the insert;
    ``fence`` runs in the append transaction after the insert. Raising from either serves nothing."""
    instance_id = str(uuid4())
    payload = {
        "instance_id": instance_id,
        "score_run_id": str(score.score_run_id) if score.score_run_id is not None else None,
        "content_ref": content_reference(
            store="sessions",
            key=str(session_id),
            field=f"feedback_instance_content.{instance_id}",
            body=content["text"],
        ),
        "content_sha256": hashlib.sha256(content["text"].encode()).hexdigest(),
        "scorer_version": score.scorer_version,
        "copy_version": FEEDBACK_COPY_VERSION,
        "feedback_condition": feedback_condition,
    }

    debrief = content["debrief"]
    counts = {
        section["key"]: {"praise": len(section["did_well"]), "tips": len(section["improve"])}
        for section in debrief.get("fluency_sections", [])
    }
    payload["line_counts"] = counts
    if not any(row["praise"] or row["tips"] for row in counts.values()):
        check = debrief.get("card_check") or {}
        failed = check.get("status") == "failed" or bool(check.get("failed_dimensions"))
        payload["empty_reason"] = "card_check_failed" if failed else "no_written_lines"

    def retain(db: Any) -> None:
        if fence is not None:
            fence(db)
        retain_feedback_content(db, tenant_id=tenant_id, session_id=str(session_id), instance_id=instance_id,
                                content=content)

    inserted = session_repository.append_events(
        session_id,
        [{"event_type": "feedback_instance_served", "payload": payload}],
        producer="session_lifecycle",
        unique_event_types=frozenset({"feedback_instance_served"}),
        session_guard=session_guard,
        on_insert=retain,
    )
    if inserted:
        return instance_id, content
    existing = first_served_feedback(tenant_id=tenant_id, session_id=session_id)
    if existing is None:
        raise RuntimeError("feedback_instance_missing_after_conflict")
    return existing[0]["instance_id"], existing[1]
