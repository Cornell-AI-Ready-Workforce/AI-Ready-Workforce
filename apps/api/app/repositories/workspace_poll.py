"""Cheap PostgreSQL row-version reads for workspace conditional requests."""
from __future__ import annotations

import hashlib
import json

from sqlalchemy import Numeric, String, Text, and_, case, cast, func, literal, literal_column, select
from sqlalchemy.dialects.postgresql import JSONB, aggregate_order_by

from app.db.router import get_session_for_current_tenant, get_session_for_tenant
from app.models.workspace import (
    CandidateWorkspaceArtifactModel,
    CandidateWorkspaceArtifactRevisionModel,
    CandidateWorkspaceChangeSetModel,
    CandidateWorkspaceContextItemModel,
    CandidateWorkspaceMessageModel,
    CandidateWorkspaceToolInvocationModel,
)
from app.models.events import (
    EventLogModel,
)
from app.models.model_calls import (
    LLMCallRecordModel,
)
from app.models.sessions import (
    SessionModel,
)


# Every input of the artifact list: its body reads no other table.
_FILE_INPUTS = (
    (SessionModel, SessionModel.id),
    (CandidateWorkspaceArtifactModel, CandidateWorkspaceArtifactModel.artifact_id),
    (CandidateWorkspaceArtifactRevisionModel, CandidateWorkspaceArtifactRevisionModel.revision_id),
)
_PROJECTION_INPUTS = (
    *_FILE_INPUTS,
    (EventLogModel, EventLogModel.id),
    (CandidateWorkspaceMessageModel, CandidateWorkspaceMessageModel.message_id),
    (CandidateWorkspaceChangeSetModel, CandidateWorkspaceChangeSetModel.changeset_id),
    (CandidateWorkspaceContextItemModel, CandidateWorkspaceContextItemModel.context_item_id),
    (CandidateWorkspaceToolInvocationModel, CandidateWorkspaceToolInvocationModel.invocation_id),
    (LLMCallRecordModel, LLMCallRecordModel.id),
)


def workspace_poll_version(session_id: str, *, tenant_id: str, files_only: bool = False) -> str:
    # Include every projection input, including in-place retention purges and
    # changeset transitions. A max message/event id alone misses these writes.
    # xmin identifies an MVCC row version without fetching JSON/text bodies.
    versions = []
    for model, key in _FILE_INPUTS if files_only else _PROJECTION_INPUTS:
        row_version = key + ":" + cast(literal_column(f"{model.__tablename__}.xmin"), String)
        session_column = SessionModel.id if model is SessionModel else model.session_id
        versions.append(select(func.md5(func.string_agg(row_version, aggregate_order_by(literal(","), key)))).where(
            model.tenant_id == tenant_id,
            session_column == session_id,
        ).scalar_subquery())
    # xmin is 32-bit; the current 64-bit transaction epoch prevents reuse after
    # wraparound. This value changes only once per 2**32 database transactions.
    epoch = func.floor(cast(cast(func.pg_snapshot_xmax(func.pg_current_snapshot()), String), Numeric) / 4294967296)
    with get_session_for_tenant(tenant_id) as db:
        values = db.execute(select(epoch, *versions)).one()
    return hashlib.sha256(json.dumps(list(values), default=str).encode()).hexdigest()


def has_preflight_acknowledgement(session_id: str, *, tenant_id: str | None = None) -> bool:
    # Polls avoid loading event payloads; this rule and services.assessment_preflight.has_candidate_preflight_acknowledgement must change together.
    from app.events.preflight import ASSESSMENT_PREFLIGHT_ACK_EVENT

    query = select(EventLogModel.id).where(
        EventLogModel.session_id == session_id,
        EventLogModel.event_type == ASSESSMENT_PREFLIGHT_ACK_EVENT,
    )
    if tenant_id is not None:
        query = query.where(EventLogModel.tenant_id == tenant_id)
    db_session = get_session_for_tenant(tenant_id) if tenant_id is not None else get_session_for_current_tenant()
    with db_session as db:
        return db.scalar(select(query.exists()))


def list_workspace_artifacts(session_id: str, *, tenant_id: str | None = None) -> list[dict]:
    from app.core.workspace_errors import WorkspaceConflictError
    from app.repositories.store import store

    artifact = CandidateWorkspaceArtifactModel
    revision = CandidateWorkspaceArtifactRevisionModel
    # Service callers retain the store's principal-scoped routing and forced RLS.
    db_session = get_session_for_tenant(tenant_id) if tenant_id is not None else get_session_for_current_tenant()
    with db_session as db:
        statement = select(artifact, revision).outerjoin(revision, (
            (revision.revision_id == artifact.latest_revision_id)
            & (revision.tenant_id == artifact.tenant_id)
            & (revision.session_id == artifact.session_id)
            & (revision.artifact_id == artifact.artifact_id)
        )).where(
            artifact.session_id == session_id,
        ).order_by(artifact.created_at)
        if tenant_id is not None:
            statement = statement.where(artifact.tenant_id == tenant_id)
        rows = db.execute(statement).all()
        result = []
        for artifact_row, revision_row in rows:
            if artifact_row.latest_revision_id and revision_row is None:
                raise WorkspaceConflictError("revision_not_found")
            result.append({
                **store.candidate_workspace_artifacts._serialize_row(artifact_row),
                "latest_revision": store.candidate_workspace_artifact_revisions._serialize_row(revision_row)
                if revision_row is not None else None,
            })
    return result


def read_workspace_artifact_lineage(db, session_id: str, *, tenant_id: str) -> tuple[list[dict], dict[str, dict]]:
    artifact = CandidateWorkspaceArtifactModel
    revision = CandidateWorkspaceArtifactRevisionModel
    artifacts = db.execute(select(
        artifact.artifact_id, artifact.session_id, artifact.latest_revision_id, artifact.status, artifact.title,
    ).where(
        artifact.tenant_id == tenant_id, artifact.session_id == session_id,
    ).order_by(artifact.created_at)).mappings().all()
    if not artifacts:
        return [], {}
    revisions = db.execute(select(
        revision.revision_id, revision.artifact_id, revision.session_id,
        revision.revision_number, revision.parent_revision_id,
        case((revision.revision_number == 1, revision.metadata_json)).label("metadata"),
    ).where(
        revision.tenant_id == tenant_id, revision.session_id == session_id,
    )).mappings()
    return [dict(row) for row in artifacts], {row["revision_id"]: dict(row) for row in revisions}


def _valid_jsonb(value):
    # The JSON column can hold escapes that JSONB rejects. Invalid bodies
    # become SQL NULL so they fail the seed match.
    return cast(case((func.pg_input_is_valid(value, "jsonb"), value)), JSONB)


def workspace_seed_matches(db, session_id: str, *, tenant_id: str, seeds: dict) -> bool:
    if not seeds:
        return True
    revision = CandidateWorkspaceArtifactRevisionModel
    seed_rows = and_(
        revision.tenant_id == tenant_id, revision.session_id == session_id,
        revision.revision_id.in_(seeds),
    )
    expected = _valid_jsonb(literal(json.dumps(seeds), type_=Text)).op("->")(revision.revision_id)
    # CASE confines conversion to these seeds even if PostgreSQL reorders the WHERE conditions.
    actual = case((seed_rows, _valid_jsonb(cast(revision.content, Text))))
    matched = db.scalars(select(revision.revision_id).where(
        seed_rows, actual == expected,
    ))
    return set(matched) == seeds.keys()
