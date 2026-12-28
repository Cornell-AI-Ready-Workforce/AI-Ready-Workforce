"""Named session read shapes: the only module that projects SessionModel for these reads."""
from collections.abc import Iterable, Mapping
from datetime import datetime
import json
from typing import Any
from uuid import UUID

from pydantic import BaseModel, model_validator
from sqlalchemy import Select, select
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.types import String

from app.db.router import get_session_for_current_tenant
from app.db.id_array import any_id
from app.models.assessments import AssessmentParticipantModel, ScenarioAssignmentModel, ScenarioCopyModel
from app.models.sessions import SessionModel
from app.schemas.score_protocols import (
    frozen_scoring_protocol, is_retired_protocol, refuse_retired_protocol,
)
from app.schemas.sessions import Session


# A non-string protocol value prints in a refusal detail and a log line; this bounds its length.
_PRINTED_PROTOCOL_LIMIT = 64


def frozen_snapshot_protocol(instrument_snapshot: Any) -> str | None:
    """Item 41: the protocol the session froze, or None for a malformed snapshot (not a mapping, or no
    flow_config mapping).

    A missing key and JSON null read as unset and "" as itself, as in frozen_scoring_protocol; a non-string
    value reads as its bounded str(). Each of them is retired. A malformed snapshot is not retired; its own
    integrity path answers it.
    """
    flow_config = instrument_snapshot.get("flow_config") if isinstance(instrument_snapshot, Mapping) else None
    if not isinstance(flow_config, Mapping):
        return None
    protocol = frozen_scoring_protocol(flow_config)
    return protocol if isinstance(protocol, str) else str(protocol)[:_PRINTED_PROTOCOL_LIMIT]


def skips_finalization(instrument_snapshot: Any) -> bool:
    """Item 41: the freeze, run close and the autorevoke leave a retired or malformed snapshot as it is."""
    protocol = frozen_snapshot_protocol(instrument_snapshot)
    return protocol is None or is_retired_protocol(protocol)


def refuse_retired_frozen_protocol(protocol: str | None) -> None:
    """Raise ScoringProtocolRetiredError for a retired frozen protocol; None (malformed) passes."""
    if protocol is not None:
        refuse_retired_protocol(protocol)


class SessionAccess(BaseModel):
    id: UUID
    tenant_id: str
    candidate_id: str
    status: str
    policy: dict[str, Any]
    # Item 41: the protocol the session froze at launch, from frozen_snapshot_protocol.
    scoring_protocol: str | None

    @model_validator(mode="before")
    @classmethod
    def _frozen_protocol(cls, row: Any) -> Any:
        # The statement reads the flow_config JSON type and the raw protocol value, not the snapshot.
        if not isinstance(row, Mapping) or "flow_config_type" not in row:
            return row
        values = dict(row)
        kind, text = values.pop("flow_config_type"), values.pop("frozen_protocol_json")
        value = None if text is None else json.loads(text)
        flow_config = {"flow_config": {"scoring_protocol": value}} if kind == "object" else {}
        return values | {"scoring_protocol": frozen_snapshot_protocol(flow_config)}


class LockedSession(SessionAccess):
    raw_content_purged_at: datetime | None


class SessionGate(BaseModel):
    id: str
    status: str
    is_preview: bool


class SessionState(BaseModel):
    """What the run dashboard shows for a session."""

    id: UUID
    status: str
    policy: dict[str, Any]


class RecentSessionRead(BaseModel):
    id: UUID
    tenant_id: str
    candidate_id: str
    status: str
    created_at: datetime


class CaseIdentity(BaseModel):
    id: UUID
    title: str
    assessment_format: str


class SessionIndexRead(BaseModel):
    """Staff index row: the frozen case's identity comes from columns written with the snapshot."""

    id: UUID
    tenant_id: str
    candidate_id: str
    updated_at: datetime
    instrument_case_id: UUID
    instrument_case_title: str
    instrument_assessment_format: str

    @property
    def case(self) -> CaseIdentity:
        return CaseIdentity(id=self.instrument_case_id, title=self.instrument_case_title,
                            assessment_format=self.instrument_assessment_format)


# Select schema fields as columns; the raw row map still serves retention and exports.
_SESSION_COLUMNS = tuple(getattr(SessionModel, name) for name in Session.model_fields)
# The staff session list never returns the snapshot (excluded from the response), so it does not read it.
_LISTED_COLUMNS = tuple(getattr(SessionModel, name) for name in Session.model_fields if name != "instrument_snapshot")


class _FlowConfigType(FunctionElement):
    """The JSON type of instrument_snapshot.flow_config.

    Same SQL as cohort_report._JsonType, repeated because a repository does not import a service.
    """

    type = String()
    inherit_cache = True
    name = "flow_config_type"


@compiles(_FlowConfigType, "postgresql")
def _flow_config_type_postgresql(element: _FlowConfigType, compiler, **kw) -> str:
    return f"json_typeof({compiler.process(element.clauses, **kw)} -> 'flow_config')"


@compiles(_FlowConfigType, "sqlite")
def _flow_config_type_sqlite(element: _FlowConfigType, compiler, **kw) -> str:
    return f"json_type({compiler.process(element.clauses, **kw)}, '$.flow_config')"


class _FrozenProtocolJson(FunctionElement):
    """The JSON text of instrument_snapshot.flow_config.scoring_protocol, or NULL without the key.

    JSON text keeps a boolean, a number and an object apart in both dialects; JSON_EXTRACT gives 1 for true.
    """

    type = String()
    inherit_cache = True
    name = "frozen_protocol_json"


@compiles(_FrozenProtocolJson, "postgresql")
def _frozen_protocol_json_postgresql(element: _FrozenProtocolJson, compiler, **kw) -> str:
    return f"({compiler.process(element.clauses, **kw)} #> '{{flow_config,scoring_protocol}}')::text"


@compiles(_FrozenProtocolJson, "sqlite")
def _frozen_protocol_json_sqlite(element: _FrozenProtocolJson, compiler, **kw) -> str:
    return f"({compiler.process(element.clauses, **kw)} -> '$.flow_config.scoring_protocol')"


# The access and lock shapes read the flow_config type and one snapshot path, not the snapshot.
_PROTOCOL = (_FlowConfigType(SessionModel.instrument_snapshot).label("flow_config_type"),
             _FrozenProtocolJson(SessionModel.instrument_snapshot).label("frozen_protocol_json"))
_ACCESS_COLUMNS = (*(getattr(SessionModel, name) for name in SessionAccess.model_fields if name != "scoring_protocol"), *_PROTOCOL)
_LOCK_COLUMNS = (*(getattr(SessionModel, name) for name in LockedSession.model_fields if name != "scoring_protocol"), *_PROTOCOL)
_GATE_COLUMNS = tuple(getattr(SessionModel, name) for name in SessionGate.model_fields)
_STATE_COLUMNS = tuple(getattr(SessionModel, name) for name in SessionState.model_fields)
_RECENT_COLUMNS = tuple(getattr(SessionModel, name) for name in RecentSessionRead.model_fields)
_INDEX_COLUMNS = tuple(getattr(SessionModel, name) for name in SessionIndexRead.model_fields)


def get_session_access(session_id: str | UUID) -> SessionAccess | None:
    with get_session_for_current_tenant() as db:
        row = db.execute(select(*_ACCESS_COLUMNS).where(SessionModel.id == str(session_id))).mappings().one_or_none()
        return SessionAccess.model_validate(row) if row is not None else None


def lock_session(db, tenant_id: str, session_id: str | UUID) -> LockedSession | None:
    row = db.execute(select(*_LOCK_COLUMNS).where(
        SessionModel.id == str(session_id), SessionModel.tenant_id == tenant_id,
    ).with_for_update()).mappings().one_or_none()
    return LockedSession.model_validate(row) if row is not None else None


def get_current_instrument_snapshot(session_id: str | UUID) -> dict[str, Any] | None:
    # The verified principal picks the tenant engine, and forced RLS scopes the row to its tenant.
    # Read the whole column (#420).
    with get_session_for_current_tenant() as db:
        return db.scalar(select(SessionModel.instrument_snapshot).where(SessionModel.id == str(session_id)))


def get_session(factory, session_id: str | UUID) -> Session | None:
    with factory() as db:
        row = db.execute(select(*_SESSION_COLUMNS).where(SessionModel.id == str(session_id))).mappings().one_or_none()
        return Session.model_validate(row) if row is not None else None


def get_candidate_assessment(
    session_id: UUID, *, tenant_id: str, candidate_id: str,
) -> tuple[AssessmentParticipantModel, Session] | None:
    """Read the candidate's session and its unique participant in the same snapshot."""
    participant = AssessmentParticipantModel
    statement = select(participant, *_SESSION_COLUMNS).join_from(
        participant, SessionModel, participant.session_id == SessionModel.id,
    ).where(
        participant.organization_id == tenant_id, SessionModel.tenant_id == tenant_id,
        SessionModel.id == str(session_id), SessionModel.candidate_id == candidate_id,
    )
    with get_session_for_current_tenant() as db:
        row = db.execute(statement).mappings().one_or_none()
        return (row[participant], Session.model_validate(row)) if row is not None else None


def get_session_scenario_slug(tenant_id: str, task_family_id: str) -> str | None:
    # The copy keeps its assignment when follow-latest moves the run or the assignment is removed.
    statement = (
        select(ScenarioAssignmentModel.scenario_slug)
        .select_from(ScenarioCopyModel)
        .join(ScenarioAssignmentModel)
        .where(ScenarioCopyModel.tenant_id == tenant_id, ScenarioCopyModel.task_family_id == task_family_id)
    )
    with get_session_for_current_tenant() as db:
        return db.execute(statement).scalar_one_or_none()


def get_sessions(factory, session_ids: Iterable[UUID]) -> list[SessionState]:
    keys = {str(session_id) for session_id in session_ids}
    if not keys:
        return []
    with factory() as db:
        return [SessionState.model_validate(row) for row in db.execute(
            select(*_STATE_COLUMNS).where(SessionModel.id == any_id(keys))
        ).mappings()]


def list_sessions(factory, tenant_id: str, limit: int | None) -> list[Session]:
    statement = select(*_SESSION_COLUMNS).where(SessionModel.tenant_id == tenant_id).order_by(SessionModel.updated_at.desc())
    if limit is not None:
        statement = statement.limit(limit)
    with factory() as db:
        return [Session.model_validate(row) for row in db.execute(statement).mappings()]


def list_session_rows(factory, tenant_id: str, limit: int | None) -> list[Session]:
    """The staff session list. instrument_snapshot stays unset; use list_sessions to read it."""
    statement = select(*_LISTED_COLUMNS).where(SessionModel.tenant_id == tenant_id).order_by(SessionModel.updated_at.desc())
    if limit is not None:
        statement = statement.limit(limit)
    with factory() as db:
        return [Session.model_validate(row) for row in db.execute(statement).mappings()]


def session_gates(db, tenant_id: str, session_ids: Iterable[str] | Select) -> dict[str, SessionGate]:
    keys = session_ids if isinstance(session_ids, Select) else {str(session_id) for session_id in session_ids}
    if not isinstance(keys, Select) and not keys:
        return {}
    return {row["id"]: SessionGate.model_validate(row) for row in db.execute(select(*_GATE_COLUMNS).where(
        SessionModel.tenant_id == tenant_id,
        SessionModel.id.in_(keys) if isinstance(keys, Select) else SessionModel.id == any_id(keys),
    )).mappings()}


# The two staff index readers keep the caller's filters, joins, order and limit.
def recent_sessions(db, statement) -> list[RecentSessionRead]:
    return [RecentSessionRead.model_validate(row) for row in db.execute(
        statement.with_only_columns(*_RECENT_COLUMNS)).mappings()]


def session_index(db, statement) -> list[SessionIndexRead]:
    return [SessionIndexRead.model_validate(row) for row in db.execute(
        statement.with_only_columns(*_INDEX_COLUMNS)).mappings()]
