"""Item 41 (J1): the autorevoke skips every session the freeze skips (retired or malformed) and leaves it active."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel
from app.services.assessment_autorevoke import sweep_expired_assessment_participants
from assessment_run_helpers import freeze_run_time
from retired_rows import RETIRED, freeze_retired_protocol, label
from test_session_protocol_access import _drop_flow_config, _refused
from test_session_timebox import _expire
from test_submission_finalization import _state, _submit, assessment, launched_workspace_session, wiped

__all__ = ["assessment", "launched_workspace_session", "wiped"]
MALFORMED = "malformed"


def _participant(session_id: str) -> tuple:
    with SessionLocal() as db:
        row = db.scalars(select(AssessmentParticipantModel).where(
            AssessmentParticipantModel.session_id == session_id)).one()
        return row.revoked_at, row.launch_token_hash


def _past_the_deadline_and_the_journey(monkeypatch) -> None:
    _expire(monkeypatch, hours=25)
    later = datetime.now(timezone.utc) + timedelta(hours=25)
    freeze_run_time(monkeypatch, lambda: later)


@pytest.mark.parametrize("kind", [*RETIRED, MALFORMED], ids=lambda kind: kind if kind == MALFORMED else label(kind))
def test_the_autorevoke_and_its_dry_run_leave_a_retired_or_malformed_session_active(
    client, assessment, monkeypatch, kind,
) -> None:
    session_id = assessment["session_id"]
    if kind == MALFORMED:
        _drop_flow_config(session_id)
    else:
        freeze_retired_protocol(session_id, protocol=kind)
    _past_the_deadline_and_the_journey(monkeypatch)
    # A candidate read past both expiries is served (a malformed snapshot keeps its own 409, as on main). It
    # persists the clock anchor, so the worker below has nothing of its own to write.
    read = client.get(f"/v1/sessions/{session_id}", headers=assessment["headers"])
    assert read.status_code == (409 if kind == MALFORMED else 200), read.text
    before = _state(session_id), _participant(session_id)
    assert before[0]["session"][0] == "active"
    assert sweep_expired_assessment_participants(dry_run=True) == 0
    assert sweep_expired_assessment_participants() == 0
    assert (_state(session_id), _participant(session_id)) == before
    if kind != MALFORMED:
        _refused(_submit(client, assessment), kind)
    assert (_state(session_id), _participant(session_id)) == before

