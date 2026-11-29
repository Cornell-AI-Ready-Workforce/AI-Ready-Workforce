"""W6a: a failed session does not block the run, and a writer waiting on the purge lock commits after it."""

import json
import logging
import threading
import time
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from app.db.session import SessionLocal
from app.repositories.runtime import session_repository
from app.repositories.session_writes import submit_transition
from app.repositories.store import store
from app.services import raw_content_purge
from helpers import create_frozen_session
from test_admin_policies import _expire_session
from test_raw_content_purge_atomicity import (  # noqa: F401 - wiped registers the fixture.
    POLICY, _expired_session, _purge, _purge_events, _receipts, _retained_state, _seed_retained_content, wiped,
)

MARKER = "secret-row-content-7f3a"
WAIT_SECONDS = 10


def _first_listed_session_always_fails(monkeypatch) -> tuple[str, str]:
    failing, committed = _expired_session("always_fails"), _expired_session("commits_after")
    listed = {str(item.id): item for item in session_repository.list_sessions("tenant_a")}
    monkeypatch.setattr(session_repository, "list_sessions", lambda *_args, **_kwargs: [listed[failing], listed[committed]])
    real_lock = raw_content_purge.lock_purge_session

    def lock_or_fail(db, *, tenant_id, session_id):
        if session_id == failing:
            raise RuntimeError(f"row content {MARKER}")
        return real_lock(db, tenant_id=tenant_id, session_id=session_id)

    monkeypatch.setattr(raw_content_purge, "lock_purge_session", lock_or_fail)
    return failing, committed


@pytest.mark.usefixtures("wiped")
def test_a_failing_session_is_recorded_and_the_next_session_still_commits(
    client, admin_headers, monkeypatch, caplog,
) -> None:
    failing, committed = _first_listed_session_always_fails(monkeypatch)

    with caplog.at_level(logging.ERROR, logger="aiw.raw_content_purge"):
        response = _purge(client, admin_headers)

    assert response.status_code == 500, response.text
    body = response.json()
    assert (body["error_code"], body["failed_session_ids"]) == ("raw_content_purge_incomplete", [failing])
    assert body["audit_recorded"] is True
    assert MARKER not in response.text
    assert session_repository.get_session(failing).final_response == "raw answer"
    assert (_purge_events(failing), _receipts(failing)) == ([], [])
    assert session_repository.get_session(committed).final_response is None
    assert (len(_purge_events(committed)), len(_receipts(committed))) == (1, 1)
    [run] = store.audit_logs.values_where(action="purge_expired")
    metadata = run["metadata"]
    assert (metadata["purge_run_id"], metadata["incomplete"]) == (body["purge_run_id"], True)
    assert (metadata["failed_session_ids"], metadata["failed_error_types"]) == ([failing], {failing: "RuntimeError"})
    assert metadata["purged_session_ids"] == [committed]
    assert [(item["session_id"], item["post_purge_verified"]) for item in metadata["proof"]] == [(committed, True)]
    assert MARKER not in json.dumps(run, default=str)
    [record] = [item for item in caplog.records if item.name == "aiw.raw_content_purge"]
    assert (record.getMessage(), record.session_id, record.error_type) == (
        "raw_content_purge_session_failed", failing, "RuntimeError")
    assert record.exc_info is None
    assert all(MARKER not in str(vars(item)) for item in caplog.records) and MARKER not in caplog.text


@pytest.mark.usefixtures("wiped")
def test_a_failed_run_audit_write_still_returns_the_incomplete_result(
    client, admin_headers, monkeypatch, caplog,
) -> None:
    failing, committed = _first_listed_session_always_fails(monkeypatch)
    real_audit = raw_content_purge.audit

    def audit_or_fail(user, action, *args, **kwargs):
        if action == "purge_expired":
            raise RuntimeError(f"audit write {MARKER}")
        return real_audit(user, action, *args, **kwargs)

    monkeypatch.setattr(raw_content_purge, "audit", audit_or_fail)

    with caplog.at_level(logging.ERROR, logger="aiw.raw_content_purge"):
        response = _purge(client, admin_headers)

    assert response.status_code == 500, response.text
    body = response.json()
    assert (body["error_code"], body["failed_session_ids"], body["audit_recorded"]) == (
        "raw_content_purge_incomplete", [failing], False)
    assert body["purge_run_id"]
    assert MARKER not in response.text
    assert store.audit_logs.values_where(action="purge_expired") == []
    assert (len(_purge_events(committed)), len(_receipts(committed))) == (1, 1)
    records = [item for item in caplog.records if item.name == "aiw.raw_content_purge"]
    assert [(item.getMessage(), item.error_type) for item in records] == [
        ("raw_content_purge_session_failed", "RuntimeError"), ("raw_content_purge_run_audit_failed", "RuntimeError")]
    assert (records[1].purge_run_id, records[1].exc_info) == (body["purge_run_id"], None)
    assert all(MARKER not in str(vars(item)) for item in caplog.records) and MARKER not in caplog.text


def _wait_for_session_lock_waiter() -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    with SessionLocal() as db:
        while time.monotonic() < deadline:
            waiting = db.scalar(text(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND wait_event_type = 'Lock' AND query ILIKE '%FROM sessions%FOR UPDATE%'"))
            db.rollback()
            if waiting:
                return
            time.sleep(0.02)
    raise AssertionError("the submit did not wait on the purge's session row lock")


@pytest.mark.usefixtures("wiped")
def test_a_submit_waiting_on_the_purge_lock_commits_after_it_and_the_next_run_clears_it(
    client, admin_headers, monkeypatch,
) -> None:
    session = create_frozen_session(candidate_id="submits_during_purge", status="in_progress", policy=POLICY)
    session_id = str(session.id)
    _expire_session(session_id)
    _seed_retained_content(session_id)
    outcome: list = []

    def submit() -> None:
        try:
            with SessionLocal() as db:
                db.execute(text(f"SET LOCAL lock_timeout = '{WAIT_SECONDS}s'"))
                outcome.append(submit_transition(
                    db, session_id=session_id, tenant_id="tenant_a", from_statuses={"in_progress"},
                    values={"final_response": "late answer", "updated_at": datetime.now(timezone.utc)}))
                db.commit()
        except Exception as exc:  # The main thread asserts on the outcome.
            outcome.append(exc)

    writer = threading.Thread(target=submit, daemon=True)
    real_append = raw_content_purge.append_purge_event

    def append_then_hold(db, **kwargs):
        real_append(db, **kwargs)
        writer.start()
        _wait_for_session_lock_waiter()

    monkeypatch.setattr(raw_content_purge, "append_purge_event", append_then_hold)
    try:
        first = _purge(client, admin_headers)
    finally:
        # The writer must stop before the wiped fixture deletes the rows.
        if writer.is_alive():
            writer.join(WAIT_SECONDS)
        assert not writer.is_alive()

    assert first.status_code == 200, first.text
    [transition] = outcome
    assert transition.applied is True
    stored = session_repository.get_session(session_id)
    assert (stored.status, stored.final_response) == ("submitted", "late answer")
    assert _retained_state(session_id)["marker"] is not None
    assert (len(_purge_events(session_id)), len(_receipts(session_id))) == (1, 1)

    monkeypatch.setattr(raw_content_purge, "append_purge_event", real_append)
    second = _purge(client, admin_headers)

    assert second.status_code == 200, second.text
    assert second.json()["purged_session_ids"] == [session_id]
    assert session_repository.get_session(session_id).final_response is None
    events = _purge_events(session_id)
    assert [item["payload"]["cleared"]["final_response"] for item in events] == [False, True]
    assert len(_receipts(session_id)) == 2
