"""Only replace a file after the model received its entire current revision."""

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from scenario_bundle_fixtures import acknowledge_preflight, bundle_library, imported
from test_assistant_persona_v3 import _v3_session
from test_ws23_scenarios import preview

from app.core.config import get_settings
from app.core.principal_context import PrincipalContext, with_principal
from app.core.security import UserContext
from app.repositories.runtime import session_repository
from app.repositories.store import store
from app.services.ai_assistant_tools import ai_assistant_host
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_assistant_turn import run_candidate_workspace_assistant_turn
from . import test_participant_edit_conflict as conflict
from .test_attached_sources import _model, _send, _turn

__all__ = ["bundle_library"]

NOTES = "outputs/notes.md"
PLAN = "outputs/plan.md"
BEFORE = "AB🎵CDé"


@pytest.fixture
def session(monkeypatch):
    monkeypatch.setattr(get_settings(), "model_assistant", "gemini/gemini-4-hydrogen")
    row = _v3_session()
    row.policy.update(raw_content_opt_in=True, direct_edit_capability_version="1.0")
    session_repository.save_session(row)
    return str(row.id)


def _create(session, path=NOTES):
    return workspace_service.create_artifact(
        session_id=session, artifact_type="md", title=path, content=BEFORE,
        created_by_actor="candidate", metadata={"path": path},
    )


def _replace(*files, text="Revised"):
    return "write", {
        "summary": "Revise", "note": "Update", "rationale": "Requested",
        "files": [{"path": f["title"], "base_revision_id": f["latest_revision_id"], "content": text} for f in files],
    }


def _writes(session):
    rows = store.candidate_workspace_tool_invocations.values_where(session_id=session, tool_name="write")
    return [row["result"] for row in rows]


def _head(file):
    return workspace_service.get_artifact(file["artifact_id"])


@pytest.mark.parametrize(("pages", "gap"), [
    ([], 0),  # Only the manifest included the current id.
    ([{"length": 4}], 2),  # Length would split the music note.
    ([{"offset": 6}], 0),
    ([{"length": 2}, {"offset": 6}], 2),
    ([{"length": 6}, {"offset": 2, "length": 6}], 8),
    ([{"offset": 3}], 0),  # Invalid UTF-8 offset. No bytes were supplied.
])
def test_unread_bytes_hold_the_entire_batch(client, candidate_headers, session, monkeypatch, pages, gap):
    plan = _create(session, PLAN)
    notes = _create(session)
    request = _send(client, candidate_headers, session, "Rewrite both.")
    _model(monkeypatch, ("read", {"path": PLAN}), *(("read", {"path": NOTES, **p}) for p in pages),
           _replace(plan, notes), "I paused.")
    _turn(client, candidate_headers, session, request)
    for file in (plan, notes):
        assert _head(file)["latest_revision_id"] == file["latest_revision_id"]
    failed, = _writes(session)
    assert failed["error_code"] == "write_requires_read"
    assert failed["path"] == NOTES
    assert failed["offset"] == gap
    assert NOTES in failed["message"]


def test_can_complete_pages_out_of_order_and_retry(client, candidate_headers, session, monkeypatch):
    notes = _create(session)
    request = _send(client, candidate_headers, session, "Rewrite my notes.")
    calls = _model(monkeypatch, ("read", {"path": NOTES, "offset": 6}),
                   ("read", {"path": NOTES, "length": 2}), _replace(notes),
                   ("read", {"path": NOTES, "offset": 1, "length": 6}), _replace(notes), "I paused.")
    result = _turn(client, candidate_headers, session, request)
    assert result["kind"] == "change_set"
    assert _head(notes)["latest_revision"]["content"] == "Revised"
    assert _turn(client, candidate_headers, session, request) == result
    assert len(calls) == 5
    refused, = [result for result in _writes(session) if result.get("error_code")]
    assert refused["offset"] == 2


def test_generator_smoke_requires_a_complete_read_before_replacement(client, operator_headers, bundle_library, monkeypatch):
    monkeypatch.setattr(get_settings(), "model_assistant", "gemini/gemini-4-hydrogen")
    launch = preview(client, operator_headers, imported(client, operator_headers)).json()
    sid = launch["session_id"]
    headers = {"Authorization": f"Bearer {launch['access_token']}", "X-AIW-Org-Slug": launch["organization_slug"]}
    acknowledge_preflight(client, sid, headers)
    notes = _create(sid)
    message = _send(client, headers, sid, "Rewrite my notes.")
    _model(monkeypatch, ("read", {"path": NOTES, "length": 2}), _replace(notes), "I paused.")
    _turn(client, headers, sid, message)
    failed, = _writes(sid)
    assert (failed["error_code"], failed["offset"]) == ("write_requires_read", 2)
    assert _head(notes)["latest_revision_id"] == notes["latest_revision_id"]


def test_group_read_and_current_carried_files_need_no_extra_read(client, candidate_headers, session, monkeypatch):
    plan, notes = _create(session, PLAN), _create(session)
    for i in range(3):
        message = _send(client, candidate_headers, session, "Review both." if i == 0 else "Rewrite both.")
        steps = [("read", {"paths": [PLAN, NOTES]})] if i == 0 else [_replace(plan, notes, text=f"New {i}")]
        calls = _model(monkeypatch, *steps, "Done.")
        _turn(client, candidate_headers, session, message)
        plan, notes = _head(plan), _head(notes)
        if i:
            assert len(calls) == 1
            for file in (plan, notes):
                assert file["latest_revision"]["content"] == f"New {i}"


@pytest.mark.parametrize("reading", ["complete", "partial", "recovered"])
def test_pending_write_after_worker_restart_uses_the_pages_actually_returned(
    client, candidate_headers, session, monkeypatch, reading,
):
    class WorkerExit(BaseException):
        pass

    compile_tool_call = ai_assistant_host.compile_changeset_tool_call

    def stop_before_compile(**kwargs):
        if reading == "recovered" and len(calls) == 2:
            return compile_tool_call(**kwargs)
        raise WorkerExit

    notes = _create(session)
    message = _send(client, candidate_headers, session, "Rewrite my notes.")
    page = {"path": NOTES} if reading == "complete" else {"path": NOTES, "length": 2}
    recover = [("read", {"path": NOTES, "offset": 2}), _replace(notes)] if reading == "recovered" else []
    calls = _model(monkeypatch, ("read", page), _replace(notes), *recover, "I paused.")
    with monkeypatch.context() as interrupted:
        interrupted.setattr(ai_assistant_host, "compile_changeset_tool_call", stop_before_compile)
        with with_principal(PrincipalContext("tenant_a", "candidate_1", "candidate_session", ("candidate",))):
            with pytest.raises(WorkerExit):
                run_candidate_workspace_assistant_turn(
                    session_id=UUID(session), request_message_id=message,
                    user=UserContext("candidate", "candidate_1", "tenant_a", "tenant-a"),
                )
    assert len(calls) == 2 + len(recover)
    monkeypatch.setattr("app.services.candidate_workspace_turn.resume._assistant_turn_stale_after", timedelta)
    # The first worker's lease is seconds old here, but a real restart leaves it to go stale.
    monkeypatch.setattr("app.services.candidate_workspace_turn.resume.lease_remaining", lambda _turn_id: None)
    result = _turn(client, candidate_headers, session, message)
    assert _turn(client, candidate_headers, session, message) == result
    whole = reading != "partial"
    assert _head(notes)["latest_revision"]["content"] == ("Revised" if whole else BEFORE)
    assert len(calls) == (2 if whole else 3) + len(recover)
    receipts = _writes(session)
    assert len(receipts) == (2 if recover else 1)
    assert sum(r.get("status") == "applied" for r in receipts) == int(whole)
    if reading != "complete":
        refused, = [r for r in receipts if r.get("error_code")]
        assert refused["error_code"] == "write_requires_read"
        assert refused["offset"] == 2


def test_new_revision_invalidates_a_previous_complete_read(client, candidate_headers, session, monkeypatch):
    notes = _create(session)
    _model(monkeypatch, ("read", {"path": NOTES}), "Done.")
    _turn(client, candidate_headers, session, _send(client, candidate_headers, session, "Read my notes."))
    head = _head(notes)["latest_revision"]
    response = client.post(
        f"/v1/sessions/{session}/workspace/artifacts/{notes['artifact_id']}/revisions", headers=candidate_headers,
        json={"client_save_id": str(uuid4()), "base_revision_id": head["revision_id"],
              "base_content_hash": head["content_hash"], "content": "My change"},
    )
    assert response.status_code == 201
    _model(monkeypatch, _replace(_head(notes)), "I paused.")
    _turn(client, candidate_headers, session, _send(client, candidate_headers, session, "Revise my notes."))
    assert _head(notes)["latest_revision"]["content"] == "My change"
    failed, = _writes(session)
    assert failed["error_code"] == "write_requires_read"


def test_long_new_file_needs_only_the_unsupplied_tail_next_time(client, candidate_headers, session, monkeypatch):
    content = "Line 🎵\n" * 8_000
    write = {"summary": "Create", "rationale": "Requested", "note": "Draft",
             "files": [{"path": NOTES, "content": content, "title": NOTES, "artifact_type": "md"}]}
    request = _send(client, candidate_headers, session, "Draft notes.")
    _model(monkeypatch, ("write", write), "I paused.")
    assert _turn(client, candidate_headers, session, request)["kind"] == "change_set"
    notes, = [f for f in workspace_service.list_artifacts(session) if f["title"] == NOTES]
    request = _send(client, candidate_headers, session, "Shorten the notes.")
    _model(monkeypatch, _replace(notes), "I paused.")
    _turn(client, candidate_headers, session, request)
    assert _head(notes)["latest_revision"]["content"] == content
    failed, = [r for r in _writes(session) if r.get("error_code")]
    assert 0 < failed["offset"] < len(content.encode())
    request = _send(client, candidate_headers, session, "Shorten the notes.")
    calls = _model(monkeypatch, ("read", {"path": NOTES, "offset": failed["offset"]}), _replace(notes), "I paused.")
    assert _turn(client, candidate_headers, session, request)["kind"] == "change_set"
    assert len(calls) == 2
    assert _head(notes)["latest_revision"]["content"] == "Revised"


@pytest.mark.parametrize("immediate", [True, False])
def test_replacement_can_use_the_current_file_only_while_it_is_visible(client, candidate_headers, monkeypatch, immediate):
    session = _v3_session()
    session.policy["direct_edit_capability_version"] = "1.0"
    session_repository.save_session(session)
    turn = conflict._turn(client, candidate_headers, monkeypatch, session)
    turn.request()
    base = turn.head()["revision_id"]

    def race():
        turn.save("16\nB")
        return conflict.edit(base, "B", "stale")

    def retry():
        assert turn.results[1]["current_file"]["content"] == "16\nB"
        return turn.write("16\n12")

    # A second partial read removes the refreshed file from the request.
    intervening = [] if immediate else [
        conflict.response(conflict.call("read", {"path": conflict.PATH, "length": 1}, "first-byte")),
    ]
    result = turn.run(conflict.response(conflict.call("read", {"path": conflict.PATH})), race, *intervening, retry)
    if immediate:
        assert result["kind"] == "change_set"
        assert turn.head()["content"] == "16\n12"
    else:
        assert turn.results[-1]["error_code"] == "write_requires_read"
        assert turn.results[-1]["offset"] == 1
        turn.unchanged(turn.results[1]["current_file"]["revision_id"])
    assert turn.run() == result
