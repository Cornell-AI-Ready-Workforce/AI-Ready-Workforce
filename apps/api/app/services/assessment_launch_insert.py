"""Launch inserts its session under a shared lock on the family's row.

Assessment launch and staff session creation (POST /v1/sessions) both insert here. A scoring switch one-shot (the private overlay file deploy/aws/one-shots/recovery-day-steps-switch.sql) updates the
family under FOR UPDATE. Launch builds the snapshot from an unlocked family read, so the insert
locks the family FOR SHARE in its own transaction and refuses when the scoring keys changed
since that read. Either the switch waits for the insert and then counts the new session, or
the insert waits for the switch and refuses with launch_family_changed. A retry builds a new
snapshot. An insert that read a retired protocol refuses after that check (L541), so the switch
counts no session from it. An insert whose snapshot has no scoring unit refuses with
scoring_unit_required: a new session scores on the unit it freezes, and the package binding
scores only sessions frozen without one.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select

from app.models.instruments import TaskFamilyModel
from app.repositories.session_insert import insert_session
from app.repositories.store import store
from app.schemas.score_protocols import SCORING_UNIT_REQUIRED, frozen_scoring_protocol, refuse_retired_protocol
from app.schemas.sessions import Session
from app.schemas.task_families import TaskFamily

LAUNCH_FAMILY_CHANGED = "launch_family_changed"


def _scoring_keys(flow_config: Any) -> tuple[Any, Any]:
    flow = flow_config if isinstance(flow_config, dict) else {}
    return frozen_scoring_protocol(flow), flow.get("scoring_binding")


def require_scoring_unit(unit: Any) -> None:
    """Refuse a new session on a family or a snapshot without a scoring unit: 409 scoring_unit_required."""
    if unit is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=SCORING_UNIT_REQUIRED)


def require_launchable_family(task_family: TaskFamily) -> None:
    """Refuse a new session on a family on a retired protocol (L541) or without a scoring unit, before any write."""
    refuse_retired_protocol(task_family.flow_config.scoring_protocol)
    require_scoring_unit(task_family.scoring_unit)


def insert_launch_session(session: Session) -> Session:
    sessions = store.sessions
    with sessions._session_factory() as db:
        current = db.execute(
            select(TaskFamilyModel.flow_config)
            .where(TaskFamilyModel.id == str(session.task_family_id))
            .where(TaskFamilyModel.tenant_id == session.tenant_id)
            .with_for_update(read=True)
        ).one_or_none()
        frozen = session.instrument_snapshot.get("flow_config")
        if current is None or _scoring_keys(current.flow_config) != _scoring_keys(frozen):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"detail": LAUNCH_FAMILY_CHANGED, "retryable": True},
            )
        # A family on a retired scoring protocol creates no session (L541). Launch also refuses
        # before its condition draw writes.
        refuse_retired_protocol(_scoring_keys(frozen)[0])
        require_scoring_unit(session.instrument_snapshot.get("scoring_unit"))
        insert_session(db, sessions, session)
        db.commit()
    return session
