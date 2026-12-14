from datetime import timedelta
from uuid import UUID

import pytest

from app.core import assessment_runs_common as clock
from app.repositories.runtime import session_repository
from app.repositories.store import store
from assessment_run_helpers import freeze_run_time
from test_session_timebox import launched_workspace_session as _launched_workspace_session

launched_workspace_session = _launched_workspace_session


@pytest.mark.parametrize("launched_workspace_session", ["self_reflection"], indirect=True)
@pytest.mark.parametrize("entry", ["sweep", "session", "self-assessment", "self-reflection", "debrief", "paused_read", "paused_sweep",
                                   "resumed_sweep", "resume_race"])
def test_timebox_freezes_before_journey_expiry(client, launched_workspace_session, monkeypatch, entry):
    from app.repositories import session_clock
    from app.services.assessment_autorevoke import sweep_expired_assessment_participants
    from app.services.score_submission import get_submit_owned_live_score_job

    session_id = UUID(launched_workspace_session["session_id"])
    session = session_repository.get_session(session_id)
    participant_id = UUID(session.policy["assessment_participant_id"])
    first = store.assessment_participants[participant_id]
    if entry.startswith(("paused", "resume")):
        from test_session_timebox import _deadline

        _deadline(client, launched_workspace_session)
        session_repository.append_events(session_id, [{"event_type": "session_timebox_paused"}],
                                         producer="session_lifecycle")
    future = clock._parse_datetime(first["launched_at"]) + timedelta(hours=24)
    freeze_run_time(monkeypatch, lambda: future)
    monkeypatch.setattr(session_clock, "_now", lambda: future)
    if entry.startswith("resume"):
        from app.services import session_finalization

        def resume():
            session_repository.append_events(session_id, [
                {"event_type": "session_timebox_resumed", "occurred_at": future - timedelta(seconds=1)}
            ], producer="session_lifecycle")

        if entry == "resume_race":
            finalize = session_finalization.finalize_submission

            def resume_then_finalize(*args, **kwargs):
                resume()
                return finalize(*args, **kwargs)

            monkeypatch.setattr(session_finalization, "finalize_submission", resume_then_finalize)
        else:
            resume()
    if entry in {"sweep", "paused_sweep", "resumed_sweep", "resume_race"}:
        assert sweep_expired_assessment_participants(dry_run=True) == 0
        assert session_repository.get_session(session_id).status == "active"
        assert sweep_expired_assessment_participants() == 0
    else:
        path = f"/v1/sessions/{session_id}" if entry in {"session", "paused_read"} else f"/v1/assessment-sessions/{session_id}/{entry}"
        response = client.get(path, headers=launched_workspace_session["headers"])
        assert response.status_code == (409 if entry == "debrief" else 200), response.text
        if entry == "session":
            assert response.json()["status"] == "submitted"
    assert session_repository.get_session(session_id).status == "submitted"
    assert session_repository.get_session(session_id).submit_source == "autorevoke"
    assert not store.assessment_participants[participant_id]["revoked_at"]
    assert get_submit_owned_live_score_job("tenant_a", session_id=str(session_id)) is not None
    assert not any(event["event_type"] == "session_voided" for event in session_repository.list_events(session_id))
