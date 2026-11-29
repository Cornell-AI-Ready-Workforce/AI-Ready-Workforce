from __future__ import annotations

import gc
import hashlib
import io
import json
import logging
import re
import shutil
from contextlib import ExitStack
from tempfile import NamedTemporaryFile, TemporaryFile
from datetime import datetime, timezone
from typing import Any, BinaryIO, get_args
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.router import TenantRoutingError, get_session_for_tenant
from app.models.assessments import (
    AssessmentParticipantModel,
    AssessmentRunModel,
)
from app.models.entities import (
    AssistantFeedbackModel,
    CalibrationAdjudicationModel,
    CalibrationScoreModel,
    EmployerSessionViewModel,
    FeedbackChatMessageModel,
    HumanReviewModel,
    InterpretationViewModel,
    ReportModel,
    ReviewQueueModel,
    ScoreResultModel,
    ScoreRunModel,
    SubmissionReviewModel,
)
from app.models.workspace import (
    CandidateWorkspaceArtifactModel,
    CandidateWorkspaceArtifactRevisionModel,
    CandidateWorkspaceChangeSetModel,
    CandidateWorkspaceContextItemModel,
    CandidateWorkspaceMessageModel,
    CandidateWorkspaceStagedOutputModel,
    CandidateWorkspaceToolInvocationModel,
)
from app.models.sessions import (
    DeliverableModel,
    OralResponseModel,
    SessionModel,
    SessionSegmentModel,
    WorkspaceDictationRecordingModel,
)
from app.models.events import (
    EventLogModel,
)
from app.models.model_calls import (
    LLMCallRecordModel,
)
from app.models.jobs import (
    JobRunModel,
)
from app.schemas.score_protocols import SCORING_PROTOCOL_RETIRED, is_retired_protocol, stored_scoring_protocol
from app.schemas.segment_annotations import SegmentFunction
from app.services.cohort_report import CohortReportStateError, display_dimension_score
from app.services.export_serialization import json_value, model_columns as _model_columns, records_jsonl, serialized_row
from app.services.export_serialization import normalized_key as _normalized_key, steps_record_exportable
from app.services.export_serialization import without_confidence_fields as _without_confidence_fields
from app.services.research_export_telemetry import _telemetry_summary
from app.services.retired_copies import session_copy
from app.services.retired_jobs import load_stored_scores, retired_copy_protocol
from app.services.score_switch_exports import report_records as _report_records
from app.services.score_switch_exports import packet_history_records as _packet_records
from app.services.retired_score_exports import retired_feedback_content, retired_payload_row
from app.db.llm_call_records import PROMPT_MESSAGES_REQUEST_PARAM


from app.services.research_export_provenance import (RESEARCH_EXPORT_SCHEMA_VERSION, RESEARCH_EXPORT_LAYOUT,
    RESEARCH_EXPORT_README, LIBRARY_COLUMNS, family_version_fields, load_provenance)

logger = logging.getLogger("aiw.research_exports")

_SCORE_STATUS_CLASSES = frozenset({"scores", "reports", "employer_analysis", "interpretations"})
FEEDBACK_INSTANCE_EXPORT_FIELDS = ("instance_id", "content_sha256", "scorer_version", "copy_version", "displayed_at")
_FIXED_ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
_PARTICIPANT_CREDENTIAL_COLUMNS = frozenset({"launch_token_hash"})
_RAW_PARTICIPANT_CREDENTIAL_METADATA_KEYS = frozenset({"next_attempt_start_url"})
_FILE_ACCESS_EVENT_TYPES = frozenset(
    {
        "artifact_viewed",
        "materials_viewed",
        "workspace_artifact_opened",
        "workspace_artifact_viewed",
    }
)
_FORBIDDEN_KEY_NAMES = frozenset(
    {
        "access_token",
        "api_key",
        "auth_token",
        "authorization",
        "cookie",
        "credential",
        "credentials",
        "id_token",
        "launch_token",
        "launch_token_hash",
        "magic_link_token",
        "password",
        "refresh_token",
        "reserved_token_hash",
        "secret",
        "session_token",
        "set_cookie",
        "token",
    }
)
_FORBIDDEN_VALUE_PATTERNS = (
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE),
    re.compile(
        r"(?:[?&]|\b)(?:access_token|auth|launch_token|magic_link_token|token)="
        r"[^\s&#]+",
        re.IGNORECASE,
    ),
    re.compile(r"\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
)


class ResearchExportNotFoundError(RuntimeError):
    pass


class ResearchExportSensitiveDataError(RuntimeError):
    def __init__(self, location: str) -> None:
        super().__init__(location)
        self.location = location


class ResearchExportUnavailableError(RuntimeError):
    def __init__(self, record_class: str) -> None:
        super().__init__(record_class)
        self.record_class = record_class


def _feedback_instance_rows(events: list[EventLogModel]) -> list[dict[str, Any]]:
    displayed = {}
    for event in events:
        if event.event_type == "feedback_instance_displayed" and event.payload.get("outcome") == "displayed":
            displayed.setdefault((event.session_id, event.payload.get("instance_id")), event.payload.get("displayed_at"))
    return [
        {"session_id": event.session_id, "score_run_id": event.payload.get("score_run_id"),
         "feedback_condition": event.payload.get("feedback_condition"),
         **{key: event.payload.get(key) for key in FEEDBACK_INSTANCE_EXPORT_FIELDS if key != "displayed_at"},
         "displayed_at": displayed.get((event.session_id, event.payload.get("instance_id")))}
        for event in events if event.event_type == "feedback_instance_served"
    ]


def _generated_at() -> datetime:
    return datetime.now(timezone.utc)


def _assert_token_free(value: Any, *, location: str) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = _normalized_key(key)
            if (
                normalized in _FORBIDDEN_KEY_NAMES
                or normalized.endswith("_credential")
                or (normalized.endswith("_token") and not normalized.endswith("_tokens"))
            ):
                raise ResearchExportSensitiveDataError(f"{location}.{key}")
            _assert_token_free(item, location=f"{location}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_token_free(item, location=f"{location}[{index}]")
        return
    if isinstance(value, str) and any(pattern.search(value) for pattern in _FORBIDDEN_VALUE_PATTERNS):
        raise ResearchExportSensitiveDataError(location)


def _raw_participant_record(row: AssessmentParticipantModel) -> dict[str, Any]:
    record = serialized_row(row, excluded_columns=_PARTICIPANT_CREDENTIAL_COLUMNS)
    launch_metadata = record.get("launch_metadata")
    if isinstance(launch_metadata, dict):
        record["launch_metadata"] = {
            key: value
            for key, value in launch_metadata.items()
            if key not in _RAW_PARTICIPANT_CREDENTIAL_METADATA_KEYS
        }
    return record


def _query_rows(
    db: Session,
    *,
    record_class: str,
    model: Any,
    criteria: tuple[Any, ...],
    order_by: tuple[Any, ...],
) -> list[Any]:
    statement = select(model).where(*criteria).order_by(*order_by)
    try:
        return list(db.execute(statement).scalars().all())
    except Exception as exc:
        logger.warning(
            "research export record fetch failed record_class=%s error_type=%s",
            record_class,
            type(exc).__name__,
        )
        raise ResearchExportUnavailableError(record_class) from exc


def _session_rows(
    db: Session,
    *,
    record_class: str,
    model: Any,
    tenant_id: str,
    session_ids: list[str],
    order_by: tuple[Any, ...],
) -> list[Any]:
    if not session_ids:
        return []
    return _query_rows(
        db,
        record_class=record_class,
        model=model,
        criteria=(
            model.tenant_id == tenant_id,
            model.session_id.in_(session_ids),
        ),
        order_by=order_by,
    )


def _sessions(db: Session, *, tenant_id: str, session_ids: list[str]) -> list[Any]:
    criteria = (SessionModel.tenant_id == tenant_id, SessionModel.id.in_(session_ids))
    return _query_rows(db, record_class="sessions", model=SessionModel, criteria=criteria,
                       order_by=(SessionModel.id,)) if session_ids else []


# Export order of the record classes that steps_records.py also reads: session_id, then these columns.
_SESSION_ORDER: dict[str, tuple[Any, tuple[str, ...]]] = {
    "events": (EventLogModel, ("stream_position", "occurred_at", "id")),
    "workspace_messages": (CandidateWorkspaceMessageModel, ("seq", "created_at", "message_id")),
    "artifacts": (CandidateWorkspaceArtifactModel, ("created_at", "artifact_id")),
    "artifact_revisions": (CandidateWorkspaceArtifactRevisionModel,
                           ("artifact_id", "revision_number", "created_at", "revision_id")),
    "changesets": (CandidateWorkspaceChangeSetModel, ("created_at", "changeset_id")),
    "workspace_context_items": (CandidateWorkspaceContextItemModel, ("created_at", "context_item_id")),
    "feedback_chat_messages": (FeedbackChatMessageModel, ("created_at", "id")),
    "score_runs": (ScoreRunModel, ("created_at", "id")),
    "scores": (ScoreResultModel, ("scored_at", "id")),
}
PACKET_RAW_RECORD_CLASSES = ("events", "workspace_messages", "artifacts", "artifact_revisions", "changesets",
                             "workspace_context_items")


def _ordered_rows(db: Session, name: str, *, tenant_id: str, session_ids: list[str]) -> list[Any]:
    model, order = _SESSION_ORDER[name]
    return _session_rows(db, record_class=name, model=model, tenant_id=tenant_id, session_ids=session_ids,
                         order_by=(model.session_id, *(getattr(model, column) for column in order)))


def _serialized(db: Session, names: tuple[str, ...], *, tenant_id: str, session_ids: list[str]) -> dict[str, list[Any]]:
    return {name: [serialized_row(row) for row in _ordered_rows(db, name, tenant_id=tenant_id, session_ids=session_ids)]
            for name in names}



# Model and join keys for every archive record class. None marks a hand-built row.
RAW_RECORD_CLASSES = {
    "participants": (AssessmentParticipantModel, ("id", "run_id", "session_id", "attempt_group_id", "source_session_id")),
    "sessions": (SessionModel, ("id", "task_family_id")),
    "submissions": (None, ("session_id",)),
    "session_segments": (SessionSegmentModel, ("session_id",)),
    "artifact_revisions": (CandidateWorkspaceArtifactRevisionModel, ("session_id", "artifact_id", "revision_id", "parent_revision_id", "created_from_changeset_id")),
    "artifacts": (CandidateWorkspaceArtifactModel, ("session_id", "artifact_id", "latest_revision_id")),
    "changesets": (CandidateWorkspaceChangeSetModel, ("session_id", "changeset_id", "supersedes_changeset_id")),
    "deliverables": (DeliverableModel, ("session_id", "id")),
    "events": (EventLogModel, ("session_id", "id", "stream_position")),
    "feedback_chat_events": (EventLogModel, ("session_id", "id", "stream_position")),
    "feedback_chat_messages": (FeedbackChatMessageModel, ("session_id",)),
    "file_accesses": (EventLogModel, ("session_id", "id", "stream_position")),
    "llm_calls": (LLMCallRecordModel, ("session_id", "score_run_id", "assistant_turn_id", "request_message_id", "tool_invocation_id")),
    "oral_responses": (OralResponseModel, ("session_id", "id")),
    "staged_outputs": (CandidateWorkspaceStagedOutputModel, ("session_id", "staged_output_id")),
    "workspace_messages": (CandidateWorkspaceMessageModel, ("session_id", "message_id")),
    "workspace_context_items": (CandidateWorkspaceContextItemModel, ("session_id", "context_item_id")),
    "workspace_dictation_recordings": (WorkspaceDictationRecordingModel, ("session_id", "receipt_id")),
    "workspace_tool_invocations": (CandidateWorkspaceToolInvocationModel, ("session_id", "invocation_id", "assistant_turn_id", "request_message_id")),
}
DERIVED_RECORD_CLASSES = {
    "score_runs": (ScoreRunModel, ("session_id", "id", "rubric_record_id", "job_id")),
    "calibration_scores": (CalibrationScoreModel, ("session_id", "id", "review_id", "cohort_id")),
    "calibration_adjudications": (CalibrationAdjudicationModel, ("session_id", "id", "blind_review_ids")),
    "scores": (None, ("session_id", "score_run_id", "score_result_id")),
    "feedback_instances": (None, ("session_id", "score_run_id", "instance_id")),
    "feedback_chat_events": RAW_RECORD_CLASSES["feedback_chat_events"],
    "feedback_chat_messages": RAW_RECORD_CLASSES["feedback_chat_messages"],
    "segment_counts": (None, ("session_id",)),
    "assistant_feedback": (AssistantFeedbackModel, ("session_id", "id")),
    "cross_attempt_links": (None, ("session_id", "participant_id", "attempt_group_id", "source_session_id")),
    "debrief_answers": (None, ()),
    "employer_analysis": (EmployerSessionViewModel, ("session_id",)),
    "human_reviews": (HumanReviewModel, ("session_id",)),
    "interpretations": (InterpretationViewModel, ("session_id", "view_id")),
    "participant_context": (None, ("session_id", "participant_id", "attempt_group_id")),
    "reaction_responses": (EventLogModel, ("session_id", "id", "instance_id")),
    "self_reflection_responses": (EventLogModel, ("session_id", "id")),
    "self_assessment_responses": (EventLogModel, ("session_id", "id")),
    "reports": (ReportModel, ("session_id",)),
    "review_queue": (ReviewQueueModel, ("session_id",)),
    "submission_reviews": (SubmissionReviewModel, ("session_id", "id")),
}


def _built_record_columns() -> dict[str, dict[str, str]]:
    score_columns = _model_columns(ScoreResultModel)
    session_columns = _model_columns(SessionModel)
    family = {"family_version": "INTEGER", "family_activated_at": "DATETIME", **LIBRARY_COLUMNS}
    attempt = {**family, "attempt_group_id": "VARCHAR(36)", "attempt_index": "INTEGER",
               "participant_id": "VARCHAR(36)", "session_id": "VARCHAR(36)"}
    return {
        "submissions": {"session_id": session_columns["id"], **{
            key: session_columns[key] for key in ("final_response", "submit_source", "status", "updated_at")
        }},
        "scores": {
            **{key: score_columns[key] for key in (
                "scoring_protocol", "session_record", "model_id", "needs_human_review", "objective_metrics",
                "rubric_version", "score_run_id", "scored_at", "scorer_version", "session_id", "task_family_version",
                "trigger_codes",
            )},
            "score_result_id": score_columns["id"], "dimension_scores": "JSON", "overall_score": "JSON",
            "scored_primary_dimensions": "VARCHAR", "served": "BOOLEAN", "run_mode": "VARCHAR(16)",
        },
        "feedback_instances": {
            "session_id": "VARCHAR(36)", "score_run_id": "VARCHAR(36)", "feedback_condition": "VARCHAR",
            **dict.fromkeys(FEEDBACK_INSTANCE_EXPORT_FIELDS, "VARCHAR"),
        },
        "segment_counts": {
            "session_id": "VARCHAR(36)", "function_counts": "JSON", "annotation_result": "JSON",
            "classifier_versions": "JSON", "evaluate_correct_count": "INTEGER",
        },
        "cross_attempt_links": {**attempt, "attempt_key": "VARCHAR", "attempt_role": "VARCHAR",
                                "source_session_id": "VARCHAR(36)"},
        "participant_context": {
            "submit_source": session_columns["submit_source"],
            **attempt, "external_ref": "JSON", "feedback_condition": "VARCHAR", "participant_email": "VARCHAR",
            "role_context": "JSON", "hidden_seconds_total": "FLOAT",
            **dict.fromkeys(("paste_count", "paste_chars_max", "paste_chars_total", "hidden_count", "blurred_count"), "INTEGER"),
        },
        "debrief_answers": {},
    }


def record_schemas(export_kind: str) -> dict[str, dict[str, Any]]:
    definitions = RAW_RECORD_CLASSES if export_kind == "raw" else DERIVED_RECORD_CLASSES
    built_columns = _built_record_columns()
    schemas = {}
    for name, (model, join_keys) in definitions.items():
        columns = _model_columns(model) if model is not None else built_columns[name]
        if name == "participants":
            columns = {key: value for key, value in columns.items() if key not in _PARTICIPANT_CREDENTIAL_COLUMNS}
        elif name == "sessions":
            columns.update({"family_version": "INTEGER", "family_activated_at": "DATETIME", **LIBRARY_COLUMNS})
        elif name == "llm_calls":
            columns.update({"prompt_messages": "JSON", "prompt_body_available": "BOOLEAN"})
        elif name == "reaction_responses":
            columns.update(dict.fromkeys(FEEDBACK_INSTANCE_EXPORT_FIELDS, "VARCHAR"))
        elif name == "self_assessment_responses":
            columns.update({"attempt_index": "INTEGER", "rating": "INTEGER", "comment": "TEXT", "recorded_at": "DATETIME"})
        if export_kind == "derived":
            columns = _without_confidence_fields(columns)
            if name in _SCORE_STATUS_CLASSES:
                columns["score_status"] = "VARCHAR"
        schemas[name] = {"columns": columns, "join_keys": list(join_keys)}
    return schemas


def _schema_files(export_kind: str, record_classes: Any) -> dict[str, bytes]:
    from app.events.registry import EVENT_DEFINITIONS, PRODUCERS
    from app.events.scoring_evidence import SCORING_EVIDENCE_RULES

    events = {
        "events": {
            name: {
                "allowed_producers": sorted(definition.allowed_producers),
                "privacy_class": definition.privacy_class,
                "scoring_eligible": definition.scoring_eligible,
                "payload_schema_version": definition.payload_schema_version,
                "scoring_allowlisted": name in SCORING_EVIDENCE_RULES,
            } for name, definition in EVENT_DEFINITIONS.items()
        },
        "producers": {
            name: {"actor": producer.actor.value, "trust_class": producer.trust_class.value}
            for name, producer in PRODUCERS.items()
        },
    }
    schemas = record_schemas(export_kind)
    return {
        "README.md": RESEARCH_EXPORT_README.encode("utf-8"),
        "schema/events.json": json.dumps(events, sort_keys=True, indent=2).encode("utf-8"),
        "schema/records.json": json.dumps(
            {name: schemas[name] for name in record_classes}, sort_keys=True, indent=2,
        ).encode("utf-8"),
    }


def _event_digest(events: list[dict[str, Any]]) -> str:
    digest = hashlib.sha256()
    for event in sorted(events, key=lambda row: row["stream_position"]):
        occurred_at = datetime.fromisoformat(event["occurred_at"])
        if occurred_at.tzinfo is None:
            raise ValueError("event_digest occurred_at must include a time zone")
        occurred_at = occurred_at.astimezone(timezone.utc).isoformat()
        digest.update(json.dumps(
            {**{key: event[key] for key in ("stream_position", "event_type", "payload")}, "occurred_at": occurred_at},
            sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        ).encode("utf-8"))
    return digest.hexdigest()


def _run_scope(
    db: Session,
    *,
    run_id: UUID,
    tenant_id: str,
) -> tuple[Any, list[Any], list[Any], list[dict[str, Any]]]:
    try:
        run = db.execute(
            select(AssessmentRunModel)
            .where(AssessmentRunModel.id == str(run_id))
            .where(AssessmentRunModel.organization_id == tenant_id)
        ).scalar_one_or_none()
    except (SQLAlchemyError, RuntimeError) as exc:
        logger.warning(
            "research export record fetch failed record_class=%s error_type=%s",
            "assessment_run",
            type(exc).__name__,
        )
        raise ResearchExportUnavailableError("assessment_run") from exc
    if run is None:
        raise ResearchExportNotFoundError

    participants = _query_rows(
        db,
        record_class="participants",
        model=AssessmentParticipantModel,
        criteria=(
            AssessmentParticipantModel.organization_id == tenant_id,
            AssessmentParticipantModel.run_id == str(run_id),
        ),
        order_by=(
            AssessmentParticipantModel.session_id,
            AssessmentParticipantModel.id,
        ),
    )
    session_ids = sorted(str(row.session_id) for row in participants if row.session_id is not None)
    sessions = _sessions(db, tenant_id=tenant_id, session_ids=session_ids)
    if {str(row.id) for row in sessions} != set(session_ids):
        logger.warning(
            "research export record fetch failed record_class=%s error_type=%s "
            "expected_count=%d actual_count=%d",
            "sessions",
            ResearchExportUnavailableError.__name__,
            len(set(session_ids)),
            len({str(row.id) for row in sessions}),
        )
        raise ResearchExportUnavailableError("sessions")

    provenance = load_provenance(db, tenant_id, sessions)
    db.info["scenario_provenance"] = provenance
    participant_records = [
        serialized_row(row, excluded_columns=_PARTICIPANT_CREDENTIAL_COLUMNS) for row in participants
    ]
    session_by_id = {session.id: session for session in sessions}
    session_manifest = [
        {
            **family_version_fields(session_by_id[row["session_id"]], provenance=provenance),
            "attempt_group_id": row.get("attempt_group_id"),
            "attempt_index": row.get("attempt_index"),
            "attempt_key": row.get("source_pack_variant")
            or (
                run.attempt_keys[row["attempt_index"] - 1]
                if isinstance(row.get("attempt_index"), int) and 0 < row["attempt_index"] <= len(run.attempt_keys or [])
                else None
            ),
            "attempt_role": row.get("attempt_role"),
            "participant_email": row.get("participant_email"),
            "participant_id": row["id"],
            "session_id": row["session_id"],
        }
        for row in participant_records
        if row.get("session_id") is not None
    ]
    return run, participants, sessions, session_manifest


def _raw_records(
    db: Session,
    *,
    tenant_id: str,
    session_ids: list[str],
) -> dict[str, list[dict[str, Any]]]:
    shared = _serialized(db, (*PACKET_RAW_RECORD_CLASSES, "feedback_chat_messages"),
                         tenant_id=tenant_id, session_ids=session_ids)
    llm_calls = _session_rows(
        db,
        record_class="llm_calls",
        model=LLMCallRecordModel,
        tenant_id=tenant_id,
        session_ids=session_ids,
        order_by=(
            LLMCallRecordModel.session_id,
            LLMCallRecordModel.created_at,
            LLMCallRecordModel.call_ordinal,
            LLMCallRecordModel.id,
        ),
    )
    tool_invocations = _session_rows(
        db,
        record_class="workspace_tool_invocations",
        model=CandidateWorkspaceToolInvocationModel,
        tenant_id=tenant_id,
        session_ids=session_ids,
        order_by=(
            CandidateWorkspaceToolInvocationModel.session_id,
            CandidateWorkspaceToolInvocationModel.created_at,
            CandidateWorkspaceToolInvocationModel.assistant_turn_id,
            CandidateWorkspaceToolInvocationModel.step_index,
            CandidateWorkspaceToolInvocationModel.invocation_id,
        ),
    )
    staged_outputs = _session_rows(
        db,
        record_class="staged_outputs",
        model=CandidateWorkspaceStagedOutputModel,
        tenant_id=tenant_id,
        session_ids=session_ids,
        order_by=(
            CandidateWorkspaceStagedOutputModel.session_id,
            CandidateWorkspaceStagedOutputModel.created_at,
            CandidateWorkspaceStagedOutputModel.staged_output_id,
        ),
    )
    deliverables = _session_rows(
        db,
        record_class="deliverables",
        model=DeliverableModel,
        tenant_id=tenant_id,
        session_ids=session_ids,
        order_by=(
            DeliverableModel.session_id,
            DeliverableModel.created_at,
            DeliverableModel.id,
        ),
    )
    oral_responses = _session_rows(
        db,
        record_class="oral_responses",
        model=OralResponseModel,
        tenant_id=tenant_id,
        session_ids=session_ids,
        order_by=(
            OralResponseModel.session_id,
            OralResponseModel.created_at,
            OralResponseModel.id,
        ),
    )
    workspace_dictation_recordings = _session_rows(
        db,
        record_class="workspace_dictation_recordings",
        model=WorkspaceDictationRecordingModel,
        tenant_id=tenant_id,
        session_ids=session_ids,
        order_by=(
            WorkspaceDictationRecordingModel.session_id,
            WorkspaceDictationRecordingModel.created_at,
            WorkspaceDictationRecordingModel.receipt_id,
        ),
    )

    segments = _session_rows(
        db, record_class="session_segments", model=SessionSegmentModel,
        tenant_id=tenant_id, session_ids=session_ids,
        order_by=(SessionSegmentModel.session_id, SessionSegmentModel.segment_index),
    )

    event_records = shared["events"]
    records = {
        **shared,
        "session_segments": [serialized_row(row) for row in segments],
        "deliverables": [serialized_row(row) for row in deliverables],
        "feedback_chat_events": [row for row in event_records if row["event_type"].startswith("feedback_chat_")],
        "file_accesses": [row for row in event_records if row.get("event_type") in _FILE_ACCESS_EVENT_TYPES],
        "llm_calls": [_llm_call_record(row) for row in llm_calls],
        "oral_responses": [serialized_row(row) for row in oral_responses],
        "staged_outputs": [serialized_row(row) for row in staged_outputs],
        "workspace_dictation_recordings": [
            serialized_row(row) for row in workspace_dictation_recordings
        ],
        "workspace_tool_invocations": [serialized_row(row) for row in tool_invocations],
    }
    return records


def _raw_scope_records(*, participants: list[Any], sessions: list[Any], provenance) -> dict[str, list[dict[str, Any]]]:
    session_records = [{**serialized_row(row), **family_version_fields(row, provenance=provenance)} for row in sessions]
    for record in session_records:
        record["feedback_instance_content"] = retired_feedback_content(record["feedback_instance_content"])

    return {
        "participants": [_raw_participant_record(row) for row in participants],
        "sessions": session_records,
        "submissions": [
            {
                "session_id": row["id"],
                "final_response": row["final_response"],
                "submit_source": row["submit_source"],
                "status": row["status"],
                "updated_at": row["updated_at"],
            }
            for row in session_records
        ],
    }


def _display_score(value: float | None) -> int | None:
    if value is None:
        return None
    try:
        return display_dimension_score(float(value))
    except (CohortReportStateError, TypeError, ValueError) as exc:
        logger.warning(
            "research export record fetch failed record_class=%s error_type=%s",
            "scores",
            type(exc).__name__,
        )
        raise ResearchExportUnavailableError("scores") from exc


def _llm_call_record(row: Any) -> dict[str, Any]:
    record = serialized_row(row)
    request_params = record.get("request_params")
    if not isinstance(request_params, dict):
        logger.warning(
            "research export record fetch failed record_class=%s error_type=%s",
            "llm_calls",
            ResearchExportUnavailableError.__name__,
        )
        raise ResearchExportUnavailableError("llm_calls")
    request_params = dict(request_params)
    prompt_messages = request_params.pop(PROMPT_MESSAGES_REQUEST_PARAM, None)
    if prompt_messages is None:
        prompt_messages = request_params.pop("messages", None)
    record["prompt_body_available"] = prompt_messages is not None
    record["prompt_messages"] = prompt_messages
    record["request_params"] = request_params
    return record


def _score_record(row: Any) -> dict[str, Any]:
    provenance = {
        "scoring_protocol": row.scoring_protocol, "model_id": row.model_id, "rubric_version": row.rubric_version,
        "score_result_id": row.id, "score_run_id": row.score_run_id, "scored_at": row.scored_at,
        "scorer_version": row.scorer_version, "session_id": row.session_id, "task_family_version": row.task_family_version,
    }
    if is_retired_protocol(row.scoring_protocol):
        return {**provenance, "score_status": SCORING_PROTOCOL_RETIRED, **dict.fromkeys((
            "session_record", "scored_primary_dimensions", "dimension_scores", "needs_human_review",
            "objective_metrics", "overall_score", "trigger_codes"))}
    record = _without_confidence_fields(row.session_record)
    if not steps_record_exportable(record):
        logger.warning("research export record fetch failed record_class=%s error_type=%s", "scores", "ValidationError")
        raise ResearchExportUnavailableError("scores")
    return {
        **provenance,
        "score_status": None,
        "session_record": record,
        "scored_primary_dimensions": "|".join(
            key for key in ("delegation", "description", "discernment", "diligence") if key in (row.dimension_scores or {})
        ),
        "dimension_scores": {
            str(key): {
                "display_whole_number_out_of_5": _display_score(value),
                "raw_0_1": float(value),
            }
            for key, value in sorted((row.dimension_scores or {}).items())
        },
        "needs_human_review": row.needs_human_review,
        "objective_metrics": _without_confidence_fields(row.objective_metrics),
        "overall_score": {
            "display_whole_number_out_of_5": _display_score(row.overall_score),
            "raw_0_1": row.overall_score,
        },
        "trigger_codes": row.trigger_codes or [],
    }


def packet_session_records(
    db: Session, *, tenant_id: str, session_ids: list[str], report_session_ids: list[str]
) -> dict[str, list[dict[str, Any]]]:
    """Export-shaped sessions, PACKET_RAW_RECORD_CLASSES, scores and feedback_chat_messages rows for a steps_v1 packet.

    The rows come from the same readers and serializers as the research exports; _score_record already drops
    confidence fields. Scores and chat rows are read only for report_session_ids. The caller owns the tenant
    session and its snapshot isolation.
    """
    report = _packet_records(db, tenant_id=tenant_id, session_ids=report_session_ids)
    rows = _sessions(db, tenant_id=tenant_id, session_ids=session_ids)
    sessions = _raw_scope_records(participants=[], sessions=rows, provenance=load_provenance(db, tenant_id, rows))
    return {"sessions": sessions["sessions"], "scores": report["scores"],
            "feedback_chat_messages": report["feedback_chat_messages"],
            **_serialized(db, PACKET_RAW_RECORD_CLASSES, tenant_id=tenant_id, session_ids=session_ids)}


def _derived_records(
    *,
    run_id: UUID,
    tenant_id: str,
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    try:
        with get_session_for_tenant(tenant_id) as db:
            # One snapshot for every read, so each exported score row has its run in score_runs.
            db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            run, participants, sessions, session_manifest = _run_scope(
                db,
                run_id=run_id,
                tenant_id=tenant_id,
            )
            provenance = db.info["scenario_provenance"]
            session_ids = [item["session_id"] for item in session_manifest]
            provenance_records = {}
            for name in ("calibration_scores", "calibration_adjudications"):
                model, _join_keys = DERIVED_RECORD_CLASSES[name]
                provenance_records[name] = [serialized_row(row) for row in _session_rows(
                    db, record_class=name, model=model, tenant_id=tenant_id, session_ids=session_ids,
                    order_by=(model.session_id, model.created_at, model.id),
                )]
            segments = _session_rows(
                db, record_class="segment_counts", model=SessionSegmentModel,
                tenant_id=tenant_id, session_ids=session_ids,
                order_by=(SessionSegmentModel.session_id, SessionSegmentModel.segment_index),
            )
            annotation_results = {row.target_id: row.result_payload for row in db.scalars(select(JobRunModel).where(
                JobRunModel.tenant_id == tenant_id, JobRunModel.target_id.in_(session_ids),
                JobRunModel.job_type == 'annotate_segments', JobRunModel.result_payload.is_not(None),
            ).order_by(JobRunModel.created_at, JobRunModel.id)).all() if row.result_payload.get('annotated') is True}
            report_records = _report_records(db, tenant_id=tenant_id, session_ids=session_ids)
            stored_scores = load_stored_scores(db, tenant_id, session_ids, [])
            events = _session_rows(
                db,
                record_class="reaction_responses",
                model=EventLogModel,
                tenant_id=tenant_id,
                session_ids=session_ids,
                order_by=(
                    EventLogModel.session_id,
                    EventLogModel.stream_position,
                    EventLogModel.occurred_at,
                    EventLogModel.id,
                ),
            )
            employer_views = _session_rows(
                db,
                record_class="employer_analysis",
                model=EmployerSessionViewModel,
                tenant_id=tenant_id,
                session_ids=session_ids,
                order_by=(EmployerSessionViewModel.session_id,),
            )
            reports = _session_rows(
                db,
                record_class="reports",
                model=ReportModel,
                tenant_id=tenant_id,
                session_ids=session_ids,
                order_by=(ReportModel.session_id,),
            )
            interpretations = _session_rows(
                db,
                record_class="interpretations",
                model=InterpretationViewModel,
                tenant_id=tenant_id,
                session_ids=session_ids,
                order_by=(
                    InterpretationViewModel.session_id,
                    InterpretationViewModel.created_at,
                    InterpretationViewModel.view_id,
                ),
            )
            human_reviews = _session_rows(
                db,
                record_class="human_reviews",
                model=HumanReviewModel,
                tenant_id=tenant_id,
                session_ids=session_ids,
                order_by=(HumanReviewModel.session_id,),
            )
            review_queue = _session_rows(
                db,
                record_class="review_queue",
                model=ReviewQueueModel,
                tenant_id=tenant_id,
                session_ids=session_ids,
                order_by=(ReviewQueueModel.session_id,),
            )
            submission_reviews = _session_rows(
                db,
                record_class="submission_reviews",
                model=SubmissionReviewModel,
                tenant_id=tenant_id,
                session_ids=session_ids,
                order_by=(
                    SubmissionReviewModel.session_id,
                    SubmissionReviewModel.created_at,
                    SubmissionReviewModel.id,
                ),
            )
            assistant_feedback = _session_rows(
                db,
                record_class="assistant_feedback",
                model=AssistantFeedbackModel,
                tenant_id=tenant_id,
                session_ids=session_ids,
                order_by=(
                    AssistantFeedbackModel.session_id,
                    AssistantFeedbackModel.created_at,
                    AssistantFeedbackModel.id,
                ),
            )
    except (ResearchExportNotFoundError, ResearchExportUnavailableError):
        raise
    except (SQLAlchemyError, TenantRoutingError) as exc:
        logger.warning(
            "research export record fetch failed record_class=%s error_type=%s",
            "assessment_run",
            type(exc).__name__,
        )
        raise ResearchExportUnavailableError("assessment_run") from exc

    session_by_id = {str(row.id): row for row in sessions}
    events_by_session: dict[str, list[EventLogModel]] = {session_id: [] for session_id in session_by_id}
    for event in events:
        events_by_session[event.session_id].append(event)
    for item in session_manifest:
        item["event_digest"] = _event_digest([serialized_row(row) for row in events_by_session[item["session_id"]]])
    participant_records = [
        serialized_row(row, excluded_columns=_PARTICIPANT_CREDENTIAL_COLUMNS)
        for row in participants
        if row.session_id is not None
    ]
    segment_counts = {session_id: dict.fromkeys(get_args(SegmentFunction), 0) for session_id in session_by_id}
    for segment in segments:
        segment_counts[segment.session_id][segment.function] += 1
    feedback_instances = _feedback_instance_rows(events)
    feedback_by_session = {row["session_id"]: row for row in reversed(feedback_instances)}
    attempt_by_session = {row["session_id"]: row.get("attempt_index") or 1 for row in participant_records}
    # A view row exports its payload only when its session has a served steps_v1 score.
    # retired_copies.session_copy guards the interpretation copies below.
    live = {sid for sid in session_by_id if stored_scores.served.get(sid) == {"steps_v1"}}
    records = {
        **provenance_records,
        **report_records,
        "feedback_instances": feedback_instances,
        "feedback_chat_events": [serialized_row(row) for row in events if row.event_type.startswith("feedback_chat_")],
        "segment_counts": [
            {"session_id": session_id, "function_counts": counts,
             "annotation_result": annotation_results.get(session_id),
             "classifier_versions": sorted({row.classifier_version for row in segments if row.session_id == session_id}),
             "evaluate_correct_count": counts["Evaluate"] + counts["Correct"]}
            for session_id, counts in segment_counts.items()
        ],
        "assistant_feedback": [serialized_row(row) for row in assistant_feedback],
        "cross_attempt_links": [
            {
                **family_version_fields(session_by_id[row["session_id"]], provenance=provenance),
                "attempt_group_id": row.get("attempt_group_id"),
                "attempt_index": row.get("attempt_index"),
                "attempt_key": row.get("source_pack_variant")
                or (
                    run.attempt_keys[row["attempt_index"] - 1]
                    if isinstance(row.get("attempt_index"), int)
                    and 0 < row["attempt_index"] <= len(run.attempt_keys or [])
                    else None
                ),
                "attempt_role": row.get("attempt_role"),
                "participant_id": row["id"],
                "session_id": row["session_id"],
                "source_session_id": row.get("source_session_id"),
            }
            for row in participant_records
        ],
        "debrief_answers": [],
        "employer_analysis": [retired_payload_row(row, retired=row.session_id not in live) for row in employer_views],
        "human_reviews": [serialized_row(row) for row in human_reviews],
        "interpretations": [retired_payload_row(row, retired=bool(retired_copy_protocol(
            *session_copy(row.session_id, row.created_at), stored_scores))) for row in interpretations],
        "participant_context": [
            {
                "submit_source": session_by_id[row["session_id"]].submit_source,
                **family_version_fields(session_by_id[row["session_id"]], provenance=provenance),
                **_telemetry_summary(events_by_session[row["session_id"]]),
                "attempt_group_id": row.get("attempt_group_id"),
                "attempt_index": row.get("attempt_index"),
                "external_ref": (row.get("launch_metadata") or {}).get("external_ref"),
                "feedback_condition": (
                    session_by_id[row["session_id"]].policy.get(
                        "feedback_condition"
                    )
                    if isinstance(
                        session_by_id[row["session_id"]].policy,
                        dict,
                    )
                    else None
                ),
                "participant_email": row.get("participant_email"),
                "participant_id": row["id"],
                "role_context": (
                    session_by_id[row["session_id"]].policy.get("role_context")
                    if isinstance(session_by_id[row["session_id"]].policy, dict)
                    else None
                ),
                "session_id": row["session_id"],
            }
            for row in participant_records
        ],
        "reaction_responses": [
            {**serialized_row(row), **{key: feedback_by_session.get(row.session_id, {}).get(key)
                                      for key in FEEDBACK_INSTANCE_EXPORT_FIELDS}}
            for row in events if row.event_type == "feedback_reaction_submitted"
        ],
        "self_reflection_responses": [
            serialized_row(row)
            for row in events
            if row.event_type == "self_reflection_submitted"
        ],
        "self_assessment_responses": [
            {
                **serialized_row(row),
                "attempt_index": attempt_by_session[row.session_id],
                "rating": (row.payload or {}).get("rating"),
                "comment": (row.payload or {}).get("comment"),
                "recorded_at": json_value(row.occurred_at),
            }
            for row in events if row.event_type == "self_assessment_submitted"
        ],
        "reports": [retired_payload_row(row, retired=is_retired_protocol(
            stored_scoring_protocol(row.payload["score_result"]))) for row in reports],
        "review_queue": [serialized_row(row) for row in review_queue],
        "submission_reviews": [serialized_row(row) for row in submission_reviews],
    }
    return session_manifest, {
        record_class: [_without_confidence_fields(row) for row in rows] for record_class, rows in records.items()
    }


def _archive_bytes(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with ZipFile(buffer, mode="w", compression=ZIP_DEFLATED) as archive:
        for path, body in sorted(files.items()):
            info = ZipInfo(filename=path, date_time=_FIXED_ZIP_TIMESTAMP)
            info.compress_type = ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            archive.writestr(info, body)
    return buffer.getvalue()


def _build_research_export(
    *,
    run_id: UUID,
    export_kind: str,
    sessions: list[dict[str, Any]],
    records: dict[str, list[dict[str, Any]]],
    record_class_notes: dict[str, str] | None = None,
) -> bytes:
    if export_kind == "raw":
        events_by_session = {item["session_id"]: [] for item in sessions}
        for event in records["events"]:
            events_by_session[event["session_id"]].append(event)
        sessions = [{**item, "event_digest": _event_digest(events_by_session[item["session_id"]])} for item in sessions]
    _assert_token_free(sessions, location="manifest.sessions")
    for record_class, rows in records.items():
        _assert_token_free(rows, location=f"records.{record_class}")

    data_files = {
        f"records/{record_class}.jsonl": records_jsonl(rows) for record_class, rows in sorted(records.items())
    }
    schema_files = _schema_files(export_kind, records)
    manifest_body = _manifest_body(
        run_id=run_id,
        export_kind=export_kind,
        sessions=sessions,
        files={
            **{path: {"sha256": hashlib.sha256(body).hexdigest()} for path, body in schema_files.items()},
            **{
            path: {
                "row_count": len(records[path.removeprefix("records/").removesuffix(".jsonl")]),
                "sha256": hashlib.sha256(body).hexdigest(),
            }
            for path, body in data_files.items()
            },
        },
        record_class_notes=record_class_notes,
    )
    return _archive_bytes({"manifest.json": manifest_body, **data_files, **schema_files})


def _manifest_body(
    *,
    run_id: UUID,
    export_kind: str,
    sessions: list[dict[str, Any]],
    files: dict[str, dict[str, Any]],
    record_class_notes: dict[str, str] | None = None,
) -> bytes:
    manifest = {
        "checksums_scope": "all archive members except manifest.json",
        "export_kind": export_kind,
        "export_schema_version": RESEARCH_EXPORT_SCHEMA_VERSION,
        "exporter": {"git_sha": get_settings().git_sha, "app_version": get_settings().api_version},
        "files": files,
        "generated_at": _generated_at().isoformat(),
        "layout": RESEARCH_EXPORT_LAYOUT,
        "run_id": str(run_id),
        "sessions": sessions,
    }
    if record_class_notes:
        manifest["record_class_notes"] = record_class_notes
    return json.dumps(
        manifest,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    ).encode("utf-8")


_RAW_RECORD_CLASS_NOTES = {
    "llm_calls": (
        "prompt_body_available=false means the source call predates "
        "prompt-body persistence or its retained raw content was purged."
    ),
    "deliverables": (
        "Employer-flow deliverable rows only. Candidate Workspace "
        "deliverable links are workspace_deliverable_selection_changed "
        "events carrying the selected artifact_id and pinned "
        "artifact_revision_id. Replay ignores a selection of a file that "
        "another slot holds at that point, and the submitted set is in "
        "session_submitted.workspace_deliverables."
    ),
    "workspace_dictation_recordings": (
        "Composer dictation audio and exact provider transcripts are "
        "present only for raw-content-opted-in sessions. These records "
        "are excluded from scoring and derived exports."
    ),
}


def build_raw_research_export(*, run_id: UUID, tenant_id: str) -> BinaryIO:
    try:
        archive_file = NamedTemporaryFile(mode="w+b", suffix=".zip", buffering=0)
    except OSError as exc:
        logger.warning(
            "research export record fetch failed record_class=%s error_type=%s",
            "archive",
            type(exc).__name__,
        )
        raise ResearchExportUnavailableError("archive") from exc
    try:
        with ExitStack() as stack:
            files: dict[str, BinaryIO] = {}
            counts: dict[str, int] = {}
            checksums: dict[str, Any] = {}

            def write_records(records: dict[str, list[dict[str, Any]]]) -> None:
                for record_class, rows in records.items():
                    if record_class not in files:
                        files[record_class] = stack.enter_context(TemporaryFile(mode="w+b", buffering=0))
                        counts[record_class] = 0
                        checksums[record_class] = hashlib.sha256()
                    for row in rows:
                        _assert_token_free(row, location=f"records.{record_class}[{counts[record_class]}]")
                        body = records_jsonl([row])
                        files[record_class].write(body)
                        checksums[record_class].update(body)
                        counts[record_class] += 1

            with get_session_for_tenant(tenant_id) as db:
                _run, participants, sessions, session_manifest = _run_scope(
                    db,
                    run_id=run_id,
                    tenant_id=tenant_id,
                )
                _assert_token_free(session_manifest, location="manifest.sessions")
                # Preserve participant order, including participants with no session.
                write_records(_raw_scope_records(participants=participants, sessions=[], provenance={}))
                session_ids = [str(session.id) for session in sessions]
                for session in sessions:
                    write_records(_raw_scope_records(participants=[], sessions=[session], provenance=db.info["scenario_provenance"]))
                # The run scope is validated; release full session snapshots before reading raw rows.
                sessions.clear()
                participants.clear()
                del _run
                if session_ids:
                    del session
                write_records(_raw_records(db, tenant_id=tenant_id, session_ids=[]))
                event_digests = {}
                for session_id in session_ids:
                    records = _raw_records(db, tenant_id=tenant_id, session_ids=[session_id])
                    event_digests[session_id] = _event_digest(records["events"])
                    write_records(records)
                    del records
                    # SQLAlchemy query expression cycles otherwise accumulate between batches.
                    gc.collect(0)

            for item in session_manifest:
                item["event_digest"] = event_digests[item["session_id"]]
            schema_files = _schema_files("raw", files)
            manifest = _manifest_body(
                run_id=run_id,
                export_kind="raw",
                sessions=session_manifest,
                files={
                    **{path: {"sha256": hashlib.sha256(body).hexdigest()} for path, body in schema_files.items()},
                    **{
                    f"records/{name}.jsonl": {
                        "row_count": counts[name],
                        "sha256": checksums[name].hexdigest(),
                    }
                    for name in sorted(files)
                    },
                },
                record_class_notes=_RAW_RECORD_CLASS_NOTES,
            )
            with ZipFile(archive_file, mode="w", compression=ZIP_DEFLATED) as archive:
                members = {"manifest.json": manifest, **schema_files,
                           **{f"records/{name}.jsonl": source for name, source in files.items()}}
                for path, source in sorted(members.items()):
                    info = ZipInfo(filename=path, date_time=_FIXED_ZIP_TIMESTAMP)
                    info.compress_type = ZIP_DEFLATED
                    info.external_attr = 0o600 << 16
                    if isinstance(source, bytes):
                        archive.writestr(info, source)
                        continue
                    info.file_size = source.tell()
                    source.seek(0)
                    with archive.open(info, mode="w") as member:
                        shutil.copyfileobj(source, member, length=64 * 1024)
        archive_file.seek(0)
        return archive_file
    except BaseException as exc:
        archive_file.close()
        if isinstance(exc, (SQLAlchemyError, TenantRoutingError)):
            logger.warning(
                "research export record fetch failed record_class=%s error_type=%s",
                "assessment_run",
                type(exc).__name__,
            )
            raise ResearchExportUnavailableError("assessment_run") from exc
        if isinstance(exc, OSError):
            logger.warning(
                "research export record fetch failed record_class=%s error_type=%s",
                "archive",
                type(exc).__name__,
            )
            raise ResearchExportUnavailableError("archive") from exc
        raise


def build_derived_research_export(*, run_id: UUID, tenant_id: str) -> bytes:
    sessions, records = _derived_records(run_id=run_id, tenant_id=tenant_id)
    return _build_research_export(
        run_id=run_id,
        export_kind="derived",
        sessions=sessions,
        records=records,
        record_class_notes={
            "debrief_answers": (
                "Reserved for D89 debrief answers. The current runtime has no "
                "durable debrief-answer store, so this record class is empty."
            )
        },
    )
