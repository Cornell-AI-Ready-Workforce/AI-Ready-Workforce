"""Item 41 (D1, D10): a session frozen on a retired protocol refuses submit and workspace writes before any write."""

from __future__ import annotations

import logging
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, update

from app.core.principal_context import with_principal
from app.db.router import get_session_for_tenant
from app.db.session import engine
from app.repositories import session_reads
from app.repositories.runtime import session_repository
from app.repositories.store import store
from app.models.sessions import SessionModel
from app.schemas.score_protocols import UNSET_SCORING_PROTOCOL
from app.schemas.task_families import NEW_FLOW_SCORING_PROTOCOL
from app.services.job_dispatch import worker_principal_for_tenant
from app.services.session_timebox_sweep import sweep_current_tenant
from retired_rows import RETIRED, freeze_retired_protocol, label
from test_run_close_finalization import _close
from test_session_timebox import _deadline, _expire
from session_fixture_writes import save_session_in_status
from test_session_read_projections import assert_projection_agrees
from test_submission_finalization import (
    _assert_no_submit_effect, _events, _state, _submit, assessment, launched_workspace_session, wiped,
)

__all__ = ["assessment", "launched_workspace_session", "wiped"]
HASH = "a" * 64


def _frozen(protocol: str | None) -> str:
    """The protocol a frozen retired row reads as; the one place that names a key-less row's value."""
    return UNSET_SCORING_PROTOCOL if protocol is None else protocol


def _refused(response, protocol: str | None) -> None:
    assert response.status_code == 409, response.text
    assert (response.json()["error_code"], response.json()["detail"]) == (
        "scoring_protocol_retired", f"scoring_protocol_retired:{_frozen(protocol)}")


def _snapshot(session_id: str):
    with get_session_for_tenant("tenant_a") as db:
        return db.get(SessionModel, session_id).instrument_snapshot


def _set_flow_config(session_id: str, snapshot) -> None:
    """Write the flow_config of snapshot, or none, into the row; a non-mapping snapshot replaces the whole value.

    The repository refuses a snapshot change.
    """
    if isinstance(snapshot, dict):
        snapshot = {key: value for key, value in _snapshot(session_id).items() if key != "flow_config"} | snapshot
    with get_session_for_tenant("tenant_a") as db:
        db.execute(update(SessionModel).where(SessionModel.id == session_id).values(instrument_snapshot=snapshot))
        db.commit()


def _drop_flow_config(session_id: str) -> None:
    """A malformed snapshot: no flow_config mapping."""
    _set_flow_config(session_id, {})


def _appeal(client, assessment: dict, headers: dict | None = None):
    return client.post("/v1/appeals", headers=headers or assessment["headers"],
                       json={"session_id": assessment["session_id"], "reason": "I disagree with the score."})


def _appeals() -> int:
    return len(store.appeal_requests.values_where(tenant_id="tenant_a"))


@pytest.mark.parametrize("protocol", [*RETIRED, NEW_FLOW_SCORING_PROTOCOL], ids=label)
def test_the_access_and_lock_projections_carry_the_frozen_protocol_in_one_read(assessment, protocol) -> None:
    session_id = assessment["session_id"]
    if protocol in RETIRED:
        freeze_retired_protocol(session_id, protocol=protocol)
    statements: list[str] = []
    listener = lambda conn, cursor, statement, *rest: statements.append(statement)
    event.listen(engine, "before_cursor_execute", listener)
    try:
        access = session_reads.get_session_access(session_id)
        with session_reads.get_session_for_current_tenant() as db:
            locked = session_reads.lock_session(db, "tenant_a", session_id)
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert (access.scoring_protocol, locked.scoring_protocol) == (_frozen(protocol), _frozen(protocol))
    # One statement each; it reads the protocol path, not the whole snapshot.
    reads = [sql for sql in statements if "FROM sessions" in sql]
    assert len(reads) == 2
    assert all("sessions.instrument_snapshot #> '{flow_config,scoring_protocol}'" in sql
               and "json_typeof(sessions.instrument_snapshot -> 'flow_config')" in sql for sql in reads)


def test_the_projection_and_the_python_rule_agree_on_each_stored_protocol_shape_in_postgresql(assessment) -> None:
    session_id = assessment["session_id"]

    def read_locked():
        with session_reads.get_session_for_current_tenant() as db:
            return session_reads.lock_session(db, "tenant_a", session_id).scoring_protocol

    assert_projection_agrees(lambda: _snapshot(session_id), lambda snapshot: _set_flow_config(session_id, snapshot),
                             lambda: session_reads.get_session_access(session_id).scoring_protocol, read_locked)


def test_the_projections_read_a_snapshot_without_flow_config_as_malformed(assessment) -> None:
    _drop_flow_config(assessment["session_id"])
    access = session_reads.get_session_access(assessment["session_id"])
    with session_reads.get_session_for_current_tenant() as db:
        locked = session_reads.lock_session(db, "tenant_a", assessment["session_id"])
    assert (access.scoring_protocol, locked.scoring_protocol) == (None, None)


@pytest.mark.parametrize("protocol", RETIRED, ids=label)
@pytest.mark.parametrize("expired", [False, True], ids=["open", "expired"])
def test_submit_refuses_a_retired_session_before_any_freeze_or_write(client, assessment, monkeypatch, protocol, expired) -> None:
    session_id = assessment["session_id"]
    freeze_retired_protocol(session_id, protocol=protocol)
    if expired:
        _expire(monkeypatch)
    before = _state(session_id)
    _refused(_submit(client, assessment), protocol)
    assert _state(session_id) == before


@pytest.mark.parametrize("protocol", RETIRED, ids=label)
def test_candidate_reads_and_the_sweep_do_not_freeze_a_retired_session(client, assessment, monkeypatch, caplog, protocol) -> None:
    session_id = assessment["session_id"]
    freeze_retired_protocol(session_id, protocol=protocol)
    _expire(monkeypatch)
    before = _state(session_id)
    headers = assessment["headers"]
    assert client.get(f"/v1/sessions/{session_id}", headers=headers).status_code == 200
    assert client.get(f"/v1/sessions/{session_id}/workspace/progress", headers=headers).status_code == 200
    with caplog.at_level(logging.INFO), with_principal(worker_principal_for_tenant("tenant_a")):
        assert sweep_current_tenant() == {"submitted": 0, "failures": 0}
    # A read still persists the timebox anchor event (session_timebox_started); nothing finalizes.
    after = _state(session_id)
    assert [after[key] for key in ("session", "mirror", "jobs", "sessions")] == [
        before[key] for key in ("session", "mirror", "jobs", "sessions")]
    assert _events(session_id, "session_time_expired") == _events(session_id, "session_submitted") == []
    assert f"session_finalization_skipped_retired_protocol session_id={session_id}" in caplog.text


@pytest.mark.parametrize("protocol", RETIRED, ids=label)
def test_run_close_leaves_a_retired_session_unfinalized(client, admin_headers, assessment, protocol) -> None:
    session_id = assessment["session_id"]
    freeze_retired_protocol(session_id, protocol=protocol)
    before = _state(session_id)
    _close(client, admin_headers, session_repository.get_session(UUID(session_id)).policy["assessment_run_id"])
    assert _state(session_id) == before


@pytest.mark.parametrize("action", ["pause", "resume"])
def test_timebox_writes_refuse_a_retired_session_before_any_write(client, assessment, action) -> None:
    session_id = assessment["session_id"]
    root = f"/v1/sessions/{session_id}/timebox"
    headers = assessment["headers"]
    _deadline(client, assessment)
    if action == "resume":
        paused = client.post(f"{root}/pause", headers=headers)
        assert paused.status_code == 200, paused.text
        assert paused.json()["timebox_state"] == "paused"
    freeze_retired_protocol(session_id, protocol="moves_v1")
    before = _state(session_id)
    _refused(client.post(f"{root}/{action}", headers=headers), "moves_v1")
    assert _state(session_id) == before


def _write_routes(session_id: str) -> list[tuple[str, str, dict]]:
    root, artifact, revision = f"/v1/sessions/{session_id}/workspace", uuid4(), uuid4()
    save = {"base_revision_id": str(uuid4()), "base_content_hash": HASH, "client_save_id": str(uuid4())}
    return [
        ("POST", f"{root}/artifacts/{artifact}/revisions", {"json": save | {"content": "Draft"}}),
        ("POST", f"{root}/artifacts/{artifact}/revisions/{revision}/restore", {"json": save}),
        ("POST", f"{root}/context", {"json": {
            "context_item_id": str(uuid4()), "source_kind": "assistant_message", "source_id": "message-1",
            "source_content_hash": HASH,
            "segments": [{"text_node_id": "n1", "start_utf16": 0, "end_utf16": 1, "quote_sha256": HASH}]}}),
        ("DELETE", f"{root}/context/{uuid4()}", {}),
        ("POST", f"{root}/dictation/transcribe", {
            "data": {"duration_ms": "1250"}, "files": {"file": ("dictation.webm", b"audio", "audio/webm")}}),
        ("POST", f"{root}/messages", {"json": {"body": "Shorten this."}}),
        ("POST", f"{root}/assistant/turn", {"json": {"request_message_id": "message-1"}}),
        ("POST", f"{root}/assistant/turn/cancel", {"json": {"request_message_id": "message-1"}}),
        ("PUT", f"{root}/deliverables/memo/selection", {"json": {"artifact_id": None}}),
    ]


# Each route has its own write guard; protocol spelling uses the shared classification.
@pytest.mark.parametrize("protocol,route", [
    *(pytest.param("moves_v1", route, id=f"{route}-moves_v1") for route in range(9)),
    *(pytest.param(protocol, 5, id=f"5-{label(protocol)}") for protocol in RETIRED if protocol != "moves_v1"),
])
def test_workspace_writes_refuse_a_retired_session_before_any_write(client, assessment, protocol, route) -> None:
    session_id = assessment["session_id"]
    freeze_retired_protocol(session_id, protocol=protocol)
    before = _state(session_id)
    method, path, body = _write_routes(session_id)[route]
    _refused(client.request(method, path, headers=assessment["headers"], **body), protocol)
    assert _state(session_id) == before


# Keep every state and protocol once; neither input changes the other's guard.
@pytest.mark.parametrize("protocol,state", [
    *(pytest.param(protocol, "active", id=f"active-{label(protocol)}") for protocol in RETIRED),
    *(pytest.param("moves_v1", state, id=f"{state}-moves_v1") for state in ("expired", "submitted")),
])
def test_an_artifact_view_refuses_a_retired_session_in_every_status_and_reads_still_serve(
    client, assessment, monkeypatch, protocol, state,
) -> None:
    session_id = assessment["session_id"]
    freeze_retired_protocol(session_id, protocol=protocol)
    listed = client.get(f"/v1/sessions/{session_id}/workspace/artifacts", headers=assessment["headers"])
    assert listed.status_code == 200, listed.text
    artifact = listed.json()["items"][0]
    if state == "expired":
        _expire(monkeypatch)
    if state == "submitted":
        save_session_in_status(session_repository.get_session(UUID(session_id)).model_copy(update={"status": "submitted"}))
    before = _state(session_id)
    _refused(client.post(
        f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}/views", headers=assessment["headers"],
        json={"view_mode": "preview", "revision_id": artifact["latest_revision_id"]}), protocol)
    assert _state(session_id) == before


@pytest.mark.parametrize("protocol", RETIRED, ids=label)
def test_an_unauthorized_caller_gets_its_authorization_error_first(client, assessment, candidate_headers, protocol) -> None:
    session_id = assessment["session_id"]
    freeze_retired_protocol(session_id, protocol=protocol)
    before = _state(session_id)
    other = {"headers": candidate_headers, "session_id": session_id}
    assert _submit(client, other).status_code == 403
    method, path, body = _write_routes(session_id)[5]
    assert client.request(method, path, headers=candidate_headers, **body).status_code == 404
    assert _appeal(client, assessment, candidate_headers).status_code == 404
    assert _state(session_id) == before
    assert _appeals() == 0


@pytest.mark.parametrize("protocol", RETIRED, ids=label)
def test_an_appeal_refuses_a_retired_session_before_any_write(client, assessment, protocol) -> None:
    freeze_retired_protocol(assessment["session_id"], protocol=protocol)
    _refused(_appeal(client, assessment), protocol)
    assert _appeals() == 0


def test_an_appeal_on_a_live_session_is_created(client, assessment) -> None:
    assert _appeal(client, assessment).status_code == 201
    assert _appeals() == 1


def test_a_malformed_snapshot_keeps_its_own_error_on_submit_a_workspace_write_and_an_appeal(client, assessment) -> None:
    session_id = assessment["session_id"]
    _drop_flow_config(session_id)
    before = _state(session_id)
    submitted = _submit(client, assessment)
    assert (submitted.status_code, submitted.json()["error_code"]) == (409, "candidate_workspace_artifact_lineage_corrupt")
    method, path, body = _write_routes(session_id)[5]
    written = client.request(method, path, headers=assessment["headers"], **body)
    assert (written.status_code, written.json()["error_code"], written.json()["detail"]) == (
        409, "conflict", "session_instrument_snapshot_malformed:flow_config")
    after = _state(session_id)
    assert [after[key] for key in ("session", "mirror", "jobs")] == [before[key] for key in ("session", "mirror", "jobs")]
    # An appeal has no malformed-snapshot check of its own; it is accepted as before.
    assert _appeal(client, assessment).status_code == 201


def test_the_sweep_skips_a_malformed_snapshot_and_logs_its_id(client, assessment, monkeypatch, caplog) -> None:
    session_id = assessment["session_id"]
    _drop_flow_config(session_id)
    _expire(monkeypatch)
    before = _state(session_id)
    with caplog.at_level(logging.INFO), with_principal(worker_principal_for_tenant("tenant_a")):
        assert sweep_current_tenant() == {"submitted": 0, "failures": 0}
    # The deadline check runs before the skip check and may persist the clock anchor (J9).
    _assert_no_submit_effect(session_id, before)
    assert f"session_finalization_skipped_malformed_snapshot session_id={session_id}" in caplog.text


@pytest.mark.parametrize("protocol", RETIRED, ids=label)
def test_a_sweep_over_an_unexpired_retired_session_logs_no_skip_line(
    client, assessment, monkeypatch, caplog, protocol,
) -> None:
    session_id = assessment["session_id"]
    freeze_retired_protocol(session_id, protocol=protocol)
    # Past the tour cap, so the sweep selects the session, and well before its 45-minute deadline.
    _expire(monkeypatch, hours=0.1)
    before = _state(session_id)
    with caplog.at_level(logging.INFO), with_principal(worker_principal_for_tenant("tenant_a")):
        assert sweep_current_tenant() == {"submitted": 0, "failures": 0}
    _assert_no_submit_effect(session_id, before)
    assert "session_finalization_skipped" not in caplog.text


def test_a_non_cowork_submit_of_a_malformed_snapshot_fails_as_on_main_and_commits_nothing(client, assessment) -> None:
    session_id = assessment["session_id"]
    session_repository.set_policy_value(UUID(session_id), tenant_id="tenant_a", key="workspace_runtime", value=None)
    _drop_flow_config(session_id)
    before = _state(session_id)
    submitted = _submit(TestClient(client.app, raise_server_exceptions=False), assessment)
    assert submitted.status_code == 500, submitted.text
    _assert_no_submit_effect(session_id, before)
