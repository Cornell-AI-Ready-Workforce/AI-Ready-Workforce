from datetime import datetime, timezone

import pytest

from app.core.security import issue_access_token
from app.events.scoring_evidence import SCORING_EVIDENCE_RULES, scoring_evidence_projection
from app.repositories.runtime import session_repository
from app.services.org_directory import ensure_organization
from helpers import create_frozen_session


SIGNALS = [
    ("candidate_paste", {"target": "composer", "chars": 120, "lines": 2, "at_ms_from_start": 1000}),
    ("tab_visibility_changed", {"state": "hidden", "at_ms_from_start": 1500}),
    ("window_focus_changed", {"state": "blurred", "at_ms_from_start": 1600}),
]


def _session(*, started=True, status="in_progress"):
    session = create_frozen_session(status=status)
    if started:
        session_repository.append_events(session.id, [{
            "event_type": "session_started", "payload": {"source": "preflight_accepted"},
            "timestamp": datetime.now(timezone.utc),
        }], producer="session_lifecycle")
    return session


def test_signals_attach_only_to_owned_session_and_never_scoring(client, candidate_headers):
    session = _session()
    other = create_frozen_session(candidate_id="another-candidate")
    response = client.post(f"/v1/sessions/{session.id}/events", headers=candidate_headers,
                           json={"events": [{"event_type": kind, "payload": payload} for kind, payload in SIGNALS]})
    assert response.status_code == 202, response.text
    events = session_repository.list_events(session.id)
    for kind, payload in SIGNALS:
        recorded = next(event for event in events if event["event_type"] == kind)
        assert recorded["payload"] == payload
        assert recorded["trust_class"] == "client_observed"
        assert kind not in SCORING_EVIDENCE_RULES
        assert scoring_evidence_projection([recorded]) == []
    denied = client.post(f"/v1/sessions/{other.id}/events", headers=candidate_headers,
                         json={"events": [{"event_type": SIGNALS[0][0], "payload": SIGNALS[0][1]}]})
    assert denied.status_code == 403
    ensure_organization("tenant_b")
    alien = {"Authorization": f"Bearer {issue_access_token(user_id='candidate_1', tenant_id='tenant_b', role='candidate').access_token}"}
    denied = client.post(f"/v1/sessions/{session.id}/events", headers=alien,
                         json={"events": [{"event_type": SIGNALS[0][0], "payload": SIGNALS[0][1]}]})
    assert denied.status_code == 404
    assert not session_repository.list_events(other.id)


@pytest.mark.parametrize("patch", [
    {"text": "PRIVATE_PASTE_SENTINEL"}, {"chars": "120"}, {"chars": True},
    {"chars": -1}, {"lines": 1.5}, {"at_ms_from_start": -1}, {"target": "source"},
])
def test_paste_rejects_text_and_malformed_metadata(client, candidate_headers, caplog, patch):
    session = _session()
    response = client.post(f"/v1/sessions/{session.id}/events", headers=candidate_headers,
                          json={"events": [{"event_type": "candidate_paste", "payload": {**SIGNALS[0][1], **patch}}]})
    assert response.status_code == 422
    assert "PRIVATE_PASTE_SENTINEL" not in response.text + caplog.text
    assert not any(event["event_type"] == "candidate_paste" for event in session_repository.list_events(session.id))


@pytest.mark.parametrize("kind,payload", [
    ("tab_visibility_changed", {"state": "blurred", "at_ms_from_start": 0}),
    ("window_focus_changed", {"state": "focused", "at_ms_from_start": "0"}),
    ("tab_visibility_changed", {"state": "hidden", "at_ms_from_start": 0, "url": "private"}),
])
def test_transition_payload_is_closed_and_strict(client, candidate_headers, kind, payload):
    session = _session()
    response = client.post(f"/v1/sessions/{session.id}/events", headers=candidate_headers,
                          json={"events": [{"event_type": kind, "payload": payload}]})
    assert response.status_code == 422


@pytest.mark.parametrize("started,status", [(False, "in_progress"), (True, "submitted")])
def test_telemetry_requires_running_attempt(client, candidate_headers, started, status):
    session = _session(started=started, status=status)
    response = client.post(f"/v1/sessions/{session.id}/events", headers=candidate_headers,
                          json={"events": [{"event_type": SIGNALS[0][0], "payload": SIGNALS[0][1]}]})
    assert response.status_code == 409


def test_telemetry_never_enters_blind_prompt_events():
    from app.services.scoring import _blind_task_events

    assert _blind_task_events([{"event_type": kind, "payload": payload} for kind, payload in SIGNALS]) == []
