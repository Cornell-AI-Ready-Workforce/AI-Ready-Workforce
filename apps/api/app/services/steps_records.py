"""AI Fluency Scorer packet inputs for one session, built from research-export rows.

G1: research_exports.packet_session_records reads and serializes the rows with the export's own code.
G2: task is attempt_index and person_key is attempt_group_id. A task other than 1 or 2 is refused. A staff
preview is a Task 1 outside any run (it launches the first attempt), keyed by its participant id. A preview
Task 1 session does not count as the Task 1 partner. A single-attempt participant (attempt_role single, with
neither attempt_index nor attempt_group_id) is a Task 1 keyed by its participant id (L538). Any other
participant without both is refused.
G3: the Task 1 report is the served Task 1 score row after research_exports._score_record, picked with
export_serialization.served_score_rows (export schema 1.8). A steps_v1 record holds no card text, so its
session_record is replaced by the writer B cards the person saw: the feedback instance pinned to the served
row's score_run_id, as {"cards": {dimension: {"did_well", "improve"}}, "top_tip"}. Quotes stay under
"quote", which the mask skips. A self_reflection Task 1 serves no feedback, so its session_record is None.
A purged Task 1 revision is refused with steps_task1_revision_purged; the mask cannot read its text.
G4: seed_revisions is empty. The engine always adds the seed revisions of the Task 1 and Task 2 sessions,
which the source pack wrote at launch. The lab also added the seeds of every session in its cohort.
G10: the Task 1 feedback chat is every feedback_chat_messages row of that session, as the export.
"""

from __future__ import annotations

from typing import Any
from contextlib import nullcontext
from uuid import UUID

from aiw_scoring.engine_api import SessionRecords, Task1Context, checkpoint_digest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.assessment_runs_common import ASSESSMENT_ATTEMPT_ROLE_SINGLE
from app.db.router import TenantRoutingError, get_session_for_tenant
from app.models.assessments import AssessmentParticipantModel
from app.schemas.score_protocols import refuse_retired_protocol
from app.services.export_serialization import served_score_rows
from app.services.feedback_instances import first_served_feedback
from app.services.research_exports import (
    RESEARCH_EXPORT_SCHEMA_VERSION,
    ResearchExportUnavailableError,
    packet_session_records,
)


class StepsRecordsError(RuntimeError):
    """The message is the refusal code."""


def _participant(db: Session, *, tenant_id: str, session_id: str) -> AssessmentParticipantModel:
    participant = db.scalars(
        select(AssessmentParticipantModel).where(
            AssessmentParticipantModel.organization_id == tenant_id,
            AssessmentParticipantModel.session_id == session_id,
        )
    ).one_or_none()
    if participant is None:
        raise StepsRecordsError("steps_session_participant_missing")
    return participant


def _task1_session_id(db: Session, *, tenant_id: str, participant: AssessmentParticipantModel) -> str:
    """The one non-preview Task 1 session of the participant's attempt group in the same run."""
    found = db.scalars(
        select(AssessmentParticipantModel.session_id).where(
            AssessmentParticipantModel.organization_id == tenant_id,
            AssessmentParticipantModel.run_id == participant.run_id,
            AssessmentParticipantModel.attempt_group_id == participant.attempt_group_id,
            AssessmentParticipantModel.attempt_index == 1,
            AssessmentParticipantModel.session_id.is_not(None),
            AssessmentParticipantModel.is_preview.is_(False),
        )
    ).all()
    if len(found) != 1 or found[0] is None:
        raise StepsRecordsError("steps_task1_session_not_unique")
    return found[0]


def _records(rows: dict[str, list[dict[str, Any]]], session_id: str, task: int, person_key: str) -> SessionRecords:
    def own(name: str, key: str = "session_id") -> list[dict[str, Any]]:
        return [row for row in rows[name] if row[key] == session_id]

    return SessionRecords(
        session_id=session_id,
        task=task,
        person_key=person_key,
        sessions=own("sessions", "id"),
        events=own("events"),
        workspace_messages=own("workspace_messages"),
        artifacts=own("artifacts"),
        artifact_revisions=own("artifact_revisions"),
        changesets=own("changesets"),
        workspace_context_items=own("workspace_context_items"),
    )


def _steps_cards_seen(*, tenant_id: str, session_id: str, score_run_id: Any, db: Session | None = None) -> tuple[dict, dict]:
    """The writer B cards of the served Task 1 feedback instance (G3)."""
    try:
        served = first_served_feedback(tenant_id=tenant_id, session_id=UUID(session_id), db=db)
    except HTTPException as exc:
        raise StepsRecordsError("steps_task1_cards_unavailable") from exc
    if served is None:
        raise StepsRecordsError("steps_task1_cards_missing")
    payload, content = served
    if payload["score_run_id"] != str(score_run_id):
        raise StepsRecordsError("steps_task1_cards_run_mismatch")
    debrief = content["debrief"]
    report = {
        "cards": {section["key"]: {"did_well": section["did_well"], "improve": section["improve"]}
                  for section in debrief["fluency_sections"]},
        "top_tip": debrief["top_tip"],
    }
    return report, dict(feedback_instance_id=payload["instance_id"],
                        feedback_content_sha256=payload["content_sha256"])


def steps_packet_inputs(*, tenant_id: str, session_id: str, db: Session | None = None) -> tuple[SessionRecords, Task1Context | None]:
    """The records of session_id and, for a Task 2 session, its Task 1 context.

    All reads share one REPEATABLE READ snapshot. Every refusal raises StepsRecordsError with a code. A
    session whose attempt_index is not 1 or 2 raises steps_session_attempt_unsupported. A read failure
    raises steps_records_unavailable with the cause chained.
    """
    try:
        with (get_session_for_tenant(tenant_id) if db is None else nullcontext(db)) as connection:
            if db is None:
                connection.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            return _packet_inputs(connection, tenant_id=tenant_id, session_id=session_id)
    except (ResearchExportUnavailableError, SQLAlchemyError, TenantRoutingError) as exc:
        raise StepsRecordsError("steps_records_unavailable") from exc


def _packet_inputs(db: Session, *, tenant_id: str, session_id: str) -> tuple[SessionRecords, Task1Context | None]:
    participant = _participant(db, tenant_id=tenant_id, session_id=session_id)
    single = (participant.attempt_role == ASSESSMENT_ATTEMPT_ROLE_SINGLE
              and participant.attempt_index is None and participant.attempt_group_id is None)
    task, person_key = ((1, participant.id) if participant.is_preview or single
                        else (participant.attempt_index, participant.attempt_group_id))
    if task is None or person_key is None:
        raise StepsRecordsError("steps_session_attempt_missing")
    if task not in (1, 2):
        raise StepsRecordsError("steps_session_attempt_unsupported")
    first = _task1_session_id(db, tenant_id=tenant_id, participant=participant) if task == 2 else None
    reports = [first] if first is not None else []
    rows = packet_session_records(
        db, tenant_id=tenant_id, session_ids=[session_id, *reports], report_session_ids=reports
    )
    records = _records(rows, session_id, task, person_key)
    if first is None:
        return records, None
    manifest = {"export_schema_version": RESEARCH_EXPORT_SCHEMA_VERSION}
    served = served_score_rows(rows["scores"], manifest, StepsRecordsError)
    if not served:
        raise StepsRecordsError("steps_task1_report_missing")
    if any(row["content"] is None for row in rows["artifact_revisions"] if row["session_id"] == first):
        raise StepsRecordsError("steps_task1_revision_purged")
    # L539: a Task 1 served by a retired protocol has no record the steps scorer reads.
    refuse_retired_protocol(served[0]["scoring_protocol"])
    policy = next(row["policy"] for row in rows["sessions"] if row["id"] == first) or {}
    provenance = dict(source_score_run_id=str(served[0]["score_run_id"]),
                      score_record_sha256=checkpoint_digest(served[0]["session_record"]))
    report = None
    if policy.get("feedback_condition") != "self_reflection":
        report, receipt = _steps_cards_seen(
            tenant_id=tenant_id, session_id=first, score_run_id=served[0]["score_run_id"], db=db)
        provenance.update(receipt)
    context = Task1Context(
        session_record=report,
        feedback_chat_messages=rows["feedback_chat_messages"],
        trace=_records(rows, first, 1, person_key),
        seed_revisions=[],
        provenance=provenance,
    )
    return records, context
