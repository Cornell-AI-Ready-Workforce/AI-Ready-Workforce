"""A turn whose API process died is released in seconds; a turn whose process lives is not."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
import time

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from workspace_turn_helpers import _post_message, _record_assistant_turn, _session

from app.providers.registry import invalidate_tenant_provider_cache
from app.repositories.runtime import session_repository
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_turn import lifecycle, turn_lease


class LeaseStore:
    """A shared store whose clock the test moves."""

    def __init__(self):
        self.now = 0.0
        self.expiries = {}
        self.renewed = Event()
        self.down = False

    def set(self, key, _value, *, px):
        if self.down:
            raise RedisConnectionError("unreachable")
        self.expiries[key] = self.now + px / 1000
        self.renewed.set()

    def pttl(self, key):
        return int((self.expiries[key] - self.now) * 1000) if key in self.expiries else -2


@pytest.fixture
def leases(monkeypatch):
    store = LeaseStore()
    monkeypatch.setattr(turn_lease, "_lease_store", lambda _url: store)
    return store


def kinds(session):
    return [event["event_type"] for event in session_repository.list_events(session)]


def crashed_turn(client, headers, leases, *, silent_for):
    session = _session()
    message = _post_message(client, headers, session, "Read the brief.")
    turn = lifecycle._assistant_turn_id(session, message)
    with turn_lease.TurnLease() as lease:
        lease.hold(turn, record_loss=lambda: None)
    _record_assistant_turn(
        session_id=session, request_message_id=message, turn_id=turn, terminal_event_type=None,
        occurred_at=datetime.now(timezone.utc) - timedelta(seconds=silent_for),
    )
    leases.now += silent_for
    return session, message, turn


def test_a_crashed_process_releases_its_turn_after_45_seconds(client, candidate_headers, monkeypatch, leases):
    session, message, turn = crashed_turn(client, candidate_headers, leases, silent_for=44)
    base = f"/v1/sessions/{session}/workspace"
    held = client.get(f"{base}/conversation", headers=candidate_headers)
    assert held.json()["active_turn"]["assistant_turn_id"] == turn
    # A 304 must not hide the release from a client that polls with this validator.
    expires = datetime.fromisoformat(held.headers["etag"].split(";expires=")[1].rstrip('"'))
    assert expires - datetime.now(timezone.utc) <= timedelta(seconds=1)

    leases.now += 1
    released = client.get(f"{base}/conversation", headers=candidate_headers).json()
    assert released["active_turn"] is None
    assert released["items"][-1]["error_code"] == "assistant_turn_orphaned"
    assert released["items"][-1]["can_retry"] is True

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn",
                        lambda **_: {"choices": [{"message": {"content": "Done."}}]})
    invalidate_tenant_provider_cache("tenant_a")
    retry = client.post(f"{base}/assistant/turn", headers=candidate_headers, json={"request_message_id": message})
    assert retry.status_code == 201, retry.text
    assert [row["role"] for row in workspace_service.list_messages(session)] == ["candidate", "assistant"]


@pytest.mark.parametrize("proof", ["no key", "store unreachable", "loss recorded"])
def test_without_proof_of_a_crash_the_15_minute_rule_stands(client, candidate_headers, monkeypatch, leases, proof):
    session, message, turn = crashed_turn(client, candidate_headers, leases, silent_for=600)
    if proof == "no key":
        leases.expiries.clear()
    elif proof == "store unreachable":
        monkeypatch.setattr(leases, "pttl", lambda _key: (_ for _ in ()).throw(RedisConnectionError("unreachable")))
    else:
        lifecycle.record_turn_lease_lost(session, turn_id=turn, request_message_id=message)
    conversation = client.get(f"/v1/sessions/{session}/workspace/conversation", headers=candidate_headers).json()
    assert conversation["active_turn"]["assistant_turn_id"] == turn
    assert "assistant_turn_failed" not in kinds(session)


@pytest.mark.parametrize("store_fails", [False, True])
def test_a_live_turn_is_never_released(client, candidate_headers, monkeypatch, leases, store_fails):
    monkeypatch.setattr(turn_lease, "RENEW_SECONDS", 0.01)
    monkeypatch.setattr(turn_lease, "SURRENDER_AFTER_SECONDS", 0.02)
    session = _session()
    message = _post_message(client, candidate_headers, session, "Check the award terms.")
    entered, release = Event(), Event()

    def completion(**_kwargs):
        entered.set()
        assert release.wait(10)
        return {"choices": [{"message": {"content": "Done."}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")
    base = f"/v1/sessions/{session}/workspace"
    with ThreadPoolExecutor(max_workers=1) as executor:
        turn = executor.submit(client.post, f"{base}/assistant/turn", headers=candidate_headers,
                               json={"request_message_id": message})
        try:
            assert entered.wait(10)
            if store_fails:
                # Only this process loses the store: readers still see the key grow old.
                leases.down = True
                deadline = time.monotonic() + 10
                while turn_lease.TURN_LEASE_LOST not in kinds(session) and time.monotonic() < deadline:
                    time.sleep(0.01)
                leases.now += 600
            else:
                leases.now += 600
                leases.renewed.clear()
                assert leases.renewed.wait(10)
            conversation = client.get(f"{base}/conversation", headers=candidate_headers).json()
            assert conversation["active_turn"] is not None
        finally:
            release.set()
        assert turn.result(10).status_code == 201
    assert kinds(session).count("assistant_turn_completed") == 1
    assert kinds(session).count(turn_lease.TURN_LEASE_LOST) == int(store_fails)
    assert [row["role"] for row in workspace_service.list_messages(session)] == ["candidate", "assistant"]


def test_a_renewal_before_the_release_lock_keeps_the_turn(client, candidate_headers, monkeypatch, leases):
    session, _message, turn = crashed_turn(client, candidate_headers, leases, silent_for=60)
    append = lifecycle._append_event

    def renewed_first(*args, **kwargs):
        leases.set(turn_lease._key(turn), "1", px=turn_lease.KEY_TTL_MS)
        return append(*args, **kwargs)

    monkeypatch.setattr(lifecycle, "_append_event", renewed_first)
    conversation = client.get(f"/v1/sessions/{session}/workspace/conversation", headers=candidate_headers).json()
    assert conversation["active_turn"]["assistant_turn_id"] == turn
    assert "assistant_turn_failed" not in kinds(session)


def test_a_lease_that_becomes_readable_later_is_not_hidden_by_a_validator(client, candidate_headers, leases):
    session, _message, _turn = crashed_turn(client, candidate_headers, leases, silent_for=60)
    url = f"/v1/sessions/{session}/workspace/conversation"
    expiries, leases.expiries = leases.expiries, {}
    held = client.get(url, headers=candidate_headers)
    assert held.json()["active_turn"] is not None
    expires = datetime.fromisoformat(held.headers["etag"].split(";expires=")[1].rstrip('"'))
    assert expires - datetime.now(timezone.utc) <= timedelta(seconds=turn_lease.RELEASE_AFTER_SECONDS)
    leases.expiries = expiries
    assert client.get(url, headers=candidate_headers).json()["active_turn"] is None


def test_a_quiet_turn_with_a_fresh_lease_is_not_resumed_by_a_second_worker(client, candidate_headers, leases):
    session, message, turn = crashed_turn(client, candidate_headers, leases, silent_for=600)
    leases.set(turn_lease._key(turn), "1", px=turn_lease.KEY_TTL_MS)
    second = client.post(f"/v1/sessions/{session}/workspace/assistant/turn", headers=candidate_headers,
                         json={"request_message_id": message})
    assert second.status_code == 409, second.text
    assert "assistant_turn_resume_claimed" not in kinds(session)
