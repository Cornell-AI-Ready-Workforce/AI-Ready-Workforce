"""Import an explicitly supplied synthetic scoring fixture into the ephemeral test database."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from uuid import UUID

from sqlalchemy import DateTime, inspect, select

from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel, AssessmentRunModel
from app.models.events import EventLogModel
from app.models.score_reports import ReportModel, ScoreResultModel
from app.models.entities import ScoreRunModel
from app.models.sessions import SessionModel
from app.models.workspace import (
    CandidateWorkspaceArtifactModel, CandidateWorkspaceArtifactRevisionModel,
    CandidateWorkspaceChangeSetModel, CandidateWorkspaceContextItemModel, CandidateWorkspaceMessageModel,
)
from app.repositories.runtime import session_repository
from app.schemas.sessions import Session
from app.services.org_directory import ensure_organization
from helpers import ensure_task_family


TABLES = {
    "sessions": SessionModel,
    "runs": AssessmentRunModel,
    "participants": AssessmentParticipantModel,
    "artifacts": CandidateWorkspaceArtifactModel,
    "changesets": CandidateWorkspaceChangeSetModel,
    "artifact_revisions": CandidateWorkspaceArtifactRevisionModel,
    "workspace_messages": CandidateWorkspaceMessageModel,
    "workspace_context_items": CandidateWorkspaceContextItemModel,
    "events": EventLogModel,
    "score_runs": ScoreRunModel,
    "scores": ScoreResultModel,
    "reports": ReportModel,
}


def digest(value):
    return hashlib.sha256(value).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=lambda v: v.isoformat()).encode()


def serialize(row):
    return {attr.columns[0].name: getattr(row, attr.key) for attr in inspect(type(row)).column_attrs}


def kwargs(model, row):
    result = {}
    for attr in inspect(model).column_attrs:
        column = attr.columns[0]
        if column.name not in row:
            continue
        value = row[column.name]
        if isinstance(column.type, DateTime) and isinstance(value, str):
            value = datetime.fromisoformat(value)
        result[attr.key] = value
    return result


def import_case(path: Path):
    payload = json.loads(path.read_bytes())
    assert payload.get("synthetic_provenance"), "synthetic provenance required"
    tables = payload["tables"]
    target = str(UUID(payload["target_session_id"]))
    assert sum(row["id"] == target for row in tables["sessions"]) == 1
    tenants = {row["tenant_id"] for row in tables["sessions"]}
    assert len(tenants) == 1, "one tenant only"
    tenant = tenants.pop()
    ensure_organization(tenant, slug="latency-replay", name="Latency replay")
    for row in tables["sessions"]:
        ensure_task_family(row["task_family_id"], tenant_id=tenant)
        model = Session.model_validate({**row, "status": "submitted" if row["id"] == target else row["status"]})
        session_repository.save_session(model)
        with SessionLocal.begin() as db:
            db.get(SessionModel, row["id"]).feedback_instance_content = row.get("feedback_instance_content")
    with SessionLocal.begin() as db:
        for name, model in TABLES.items():
            if name == "sessions":
                continue
            rows = tables.get(name, [])
            if name == "artifact_revisions":
                rows = sorted(rows, key=lambda r: (r["artifact_id"], r["revision_number"]))
            for row in rows:
                if name in {"scores", "reports", "score_runs"}:
                    assert row["session_id"] != target, "target score must not be preloaded"
                data = kwargs(model, row)
                if name == "participants":
                    data.update(participant_label="Synthetic replay", participant_email="synthetic@example.test",
                                launch_token_hash=digest(row["id"].encode()), launch_metadata={})
                db.add(model(**data))
                db.flush()
    return UUID(target), payload


def reset_submission(session_id):
    """Keep the original submitted payload and evidence clock; replay the real status transition."""
    with SessionLocal.begin() as db:
        submitted = db.scalars(select(EventLogModel).where(EventLogModel.session_id == str(session_id),
                                                           EventLogModel.event_type == "session_submitted")).one()
        frozen = serialize(submitted)
        db.query(EventLogModel).filter(EventLogModel.session_id == str(session_id),
                                      EventLogModel.stream_position >= submitted.stream_position).delete()
        row = db.get(SessionModel, str(session_id))
        row.status, row.feedback_instance_content = "active", None
    return frozen


def submit_frozen(session_id, frozen):
    session = session_repository.get_session(session_id)
    original = session.model_dump(mode="json")
    original["instrument_snapshot"] = session.instrument_snapshot
    built = {**original, "status": "submitted", "submit_source": "participant"}
    transition = session_repository.submit(session_id, tenant_id=session.tenant_id, from_statuses={"active"},
                                           values={"submit_source": "participant"}, read=original, built=built,
                                           expected_artifact_revisions=None, expected_selection_position=None)
    assert transition.applied, "replay submit was refused"
    # Preserve the recorded submit envelope: only the wall-clock observation is new.
    with SessionLocal.begin() as db:
        db.add(EventLogModel(**kwargs(EventLogModel, frozen)))
    return session_repository.get_session(session_id)
