"""W6a (A-R4): a session's purge clears, marker, event and audit receipt commit in one transaction."""

import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import event, select, text, update

from app.db.session import SessionLocal
from app.db.base import Base
from app.models.entities import FeedbackChatMessageModel
from app.models.events import EventLogModel
from app.models.model_calls import LLMCallRecordModel
from app.models.sessions import DeliverableModel, OralResponseModel, SessionModel, WorkspaceDictationRecordingModel
from app.models.workspace import CandidateWorkspaceArtifactRevisionModel, CandidateWorkspaceContextItemModel
from app.repositories.feedback_content import retain_feedback_content
from app.repositories.runtime import session_repository
from app.repositories.session_writes import transition_session_status
from app.repositories.store import store
from app.services import raw_content_purge
from helpers import create_frozen_session
from test_admin_policies import _expire_session

POLICY = {"raw_content_opt_in": True, "retention_ttl_days": 1}


@pytest.fixture()
def wiped():
    try:
        yield
    finally:
        with SessionLocal() as db:
            for table in reversed(Base.metadata.sorted_tables):
                db.execute(table.delete())
            db.commit()


def _expired_session(name: str) -> str:
    session = create_frozen_session(candidate_id=name, status="submitted", final_response="raw answer", policy=POLICY)
    _expire_session(str(session.id))
    return str(session.id)


def _purge(client, admin_headers):
    return client.post("/v1/admin/policies/purge-expired", headers=admin_headers, json={})


def _purge_events(session_id: str) -> list[dict]:
    return [item for item in session_repository.list_events(session_id) if item["event_type"] == "raw_content_purged"]


def _receipts(session_id: str) -> list[dict]:
    return store.audit_logs.values_where(action="raw_content_purged", resource_id=session_id)


@contextmanager
def _purge_event_insert_fails():
    def fail(_mapper, _connection, target):
        if target.event_type == "raw_content_purged":
            raise RuntimeError("injected crash at the raw_content_purged write")

    event.listen(EventLogModel, "before_insert", fail)
    try:
        yield
    finally:
        event.remove(EventLogModel, "before_insert", fail)


def test_a_crash_before_the_purge_event_is_completed_by_the_next_run(client, admin_headers, wiped) -> None:
    session_id = _expired_session("crash_before_event")

    with _purge_event_insert_fails():
        failed = _purge(client, admin_headers)
    assert failed.status_code == 500, failed.text
    assert failed.json()["failed_session_ids"] == [session_id]
    assert _purge_events(session_id) == []

    rerun = _purge(client, admin_headers)

    assert rerun.status_code == 200, rerun.text
    assert rerun.json()["purged_session_ids"] == [session_id]
    assert session_repository.get_session(session_id).final_response is None
    assert len(_purge_events(session_id)) == 1
    assert len(_receipts(session_id)) == 1


def _seed_retained_content(session_id: str) -> None:
    """One retained row in every store the purge clears."""
    now, artifact_id, revision_id = datetime.now(timezone.utc), str(uuid4()), str(uuid4())
    ids = {"tenant": "tenant_a", "session": session_id, "artifact": artifact_id, "revision": revision_id, "now": now}
    with SessionLocal() as db:
        db.add(DeliverableModel(
            id=str(uuid4()), tenant_id="tenant_a", session_id=session_id, deliverable_type="report",
            content_markdown="raw deliverable", content_json={"memo": "raw"}, embedded_artifacts=[],
            artifact_manifest={}, raw_content_retained=True, status="submitted"))
        db.add(LLMCallRecordModel(
            id=session_id, tenant_id="tenant_a", agent_type="evaluator", provider="litellm",
            model_id_called="anthropic/claude-opus-4-6", model_id_served="bedrock/global.anthropic.claude-opus-4-6-v1",
            purpose="score_dimension", session_id=session_id, job_id="score-job-atomicity",
            request_fingerprint="1" * 64, request_params={"temperature": 0, "prompt_messages": ["raw prompt"]},
            raw_response_body="raw model body", thought_heading="raw heading", latency_ms=1,
            prompt_tokens=1, completion_tokens=1, total_tokens=2))
        db.add(OralResponseModel(
            id=str(uuid4()), tenant_id="tenant_a", session_id=session_id, question_id="question-1", clip_type="oral",
            duration_ms=1000, mime_type="audio/webm", status="recorded", transcript_text="raw oral transcript",
            transcription_model="test-model", request_id=str(uuid4()), audio_retained=True, audio_blob_b64="cmF3"))
        db.add(WorkspaceDictationRecordingModel(
            receipt_id=str(uuid4()), tenant_id="tenant_a", session_id=session_id, status="transcribed",
            mime_type="audio/webm", duration_ms=1000, size_bytes=9, audio_sha256="a" * 64,
            transcript_text="raw dictation transcript", transcript_sha256="b" * 64, provider="openai",
            model="test-transcriber", audio_retained=True, audio_bytes=b"raw audio"))
        db.execute(text(
            "INSERT INTO candidate_workspace_artifacts (artifact_id, tenant_id, session_id, artifact_type, title, "
            "status, created_by_actor, created_at, updated_at) VALUES (:artifact, :tenant, :session, 'document', "
            "'memo.md', 'candidate_owned', 'candidate', :now, :now)"), ids)
        db.execute(text(
            "INSERT INTO candidate_workspace_artifact_revisions (revision_id, tenant_id, session_id, artifact_id, "
            "revision_number, content, content_hash, metadata, created_by_actor, created_by_subject, creation_reason, "
            "client_save_id, created_at) VALUES (:revision, :tenant, :session, :artifact, 1, CAST(:content AS JSON), "
            ":hash, '{}'::json, 'candidate', 'cand', 'candidate_save', :save, :now)"),
            {**ids, "content": json.dumps("raw revision body"), "hash": "c" * 64, "save": str(uuid4())})
        db.execute(text(
            "INSERT INTO candidate_workspace_context_items (tenant_id, context_item_id, session_id, created_by_subject, "
            "source_kind, source_id, source_revision_id, source_content_hash, segments, created_at) VALUES (:tenant, "
            ":item, :session, 'cand', 'artifact_revision', :artifact, :revision, :hash, CAST(:segments AS JSON), :now)"),
            {**ids, "item": str(uuid4()), "hash": "f" * 64, "segments": json.dumps(
                [{"quote": "raw quote", "quote_sha256": "d" * 64, "quote_verified": True}])})
        for role, body in (("candidate", "raw chat question"), ("assistant", "raw chat reply")):
            db.add(FeedbackChatMessageModel(id=str(uuid4()), tenant_id="tenant_a", session_id=session_id, role=role,
                                            text=body, created_at=now, llm_call_id=None, status="delivered"))
        db.commit()
    with SessionLocal.begin() as db:
        retain_feedback_content(db, tenant_id="tenant_a", session_id=session_id, instance_id="debrief",
                                content={"version": "debrief_v1", "body": "raw feedback"})


def _rows(db, model, session_id: str, *fields: str) -> list[tuple]:
    rows = db.execute(select(model).where(model.session_id == session_id)).scalars()
    return [tuple(getattr(row, field) for field in fields) for row in rows]


def _retained_state(session_id: str) -> dict:
    with SessionLocal() as db:
        session = db.get(SessionModel, session_id)
        llm = db.get(LLMCallRecordModel, session_id)
        return {
            "final_response": session.final_response,
            "feedback": session.feedback_instance_content,
            "marker": session.raw_content_purged_at,
            "deliverables": _rows(db, DeliverableModel, session_id,
                                  "content_markdown", "content_json", "raw_content_retained"),
            "oral": _rows(db, OralResponseModel, session_id, "transcript_text", "audio_blob_b64", "audio_retained"),
            "dictation": _rows(db, WorkspaceDictationRecordingModel, session_id,
                               "transcript_text", "audio_bytes", "audio_retained", "raw_content_purged_at"),
            "revisions": _rows(db, CandidateWorkspaceArtifactRevisionModel, session_id, "content"),
            "quotes": _rows(db, CandidateWorkspaceContextItemModel, session_id, "segments"),
            "llm": (llm.raw_response_body, llm.thought_heading, llm.request_params) if llm else None,
            "chat": sorted(_rows(db, FeedbackChatMessageModel, session_id, "role", "text", "status")),
            "events": len(_purge_events(session_id)),
            "receipts": len(_receipts(session_id)),
        }


RETAINED = {
    "final_response": "raw answer", "marker": None,
    "deliverables": [("raw deliverable", {"memo": "raw"}, True)],
    "oral": [("raw oral transcript", "cmF3", True)],
    "dictation": [("raw dictation transcript", b"raw audio", True, None)],
    "revisions": [("raw revision body",)],
    "quotes": [([{"quote": "raw quote", "quote_sha256": "d" * 64, "quote_verified": True}],)],
    "llm": ("raw model body", "raw heading", {"temperature": 0, "prompt_messages": ["raw prompt"]}),
    "chat": [("assistant", "raw chat reply", "delivered"), ("candidate", "raw chat question", "delivered")],
    "events": 0, "receipts": 0,
}


def _assert_purged(state: dict) -> None:
    assert (state["final_response"], state["feedback"], state["marker"] is not None) == (None, None, True)
    assert state["deliverables"] == [("", {}, False)]
    assert state["oral"] == [("", None, False)]
    assert [row[:3] for row in state["dictation"]] == [(None, None, False)]
    assert state["revisions"] == [(None,)]
    assert state["quotes"] == [([{"quote": None, "quote_sha256": "d" * 64, "quote_verified": True}],)]
    assert state["llm"] == ("", None, {"temperature": 0})  # Replay keeps the request params without the prompt.
    assert state["chat"] == [("assistant", "", "delivered"), ("candidate", "", "delivered")]
    assert (state["events"], state["receipts"]) == (1, 1)


def _fail_on_second_write(real):
    calls = []

    def failing(*args, **kwargs):
        result = real(*args, **kwargs)
        if not kwargs.get("dry_run"):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError("injected failure after a purge write")
        return result

    return failing


@pytest.mark.parametrize("writer", [
    "purge_workspace_dictation_recordings", "purge_feedback_content", "clear_final_response", "clear_deliverables",
    "clear_oral_responses", "purge_raw_bodies_for_session", "purge_revision_content", "purge_context_quotes",
    "purge_feedback_chat_text", "append_purge_event", "audit_receipt",
])
def test_a_failure_at_any_write_rolls_back_only_that_session(client, admin_headers, wiped, monkeypatch, writer) -> None:
    first, failing = _expired_session("committed_first"), _expired_session("rolled_back_second")
    for session_id in (first, failing):
        _seed_retained_content(session_id)
    before = _retained_state(failing)
    listed = {str(item.id): item for item in session_repository.list_sessions("tenant_a")}
    monkeypatch.setattr(session_repository, "list_sessions", lambda *_args, **_kwargs: [listed[first], listed[failing]])
    if writer == "audit_receipt":
        monkeypatch.setattr(store.audit_logs, "append_in_session", _fail_on_second_write(store.audit_logs.append_in_session))
    else:
        monkeypatch.setattr(raw_content_purge, writer, _fail_on_second_write(getattr(raw_content_purge, writer)))

    response = _purge(client, admin_headers)

    assert response.status_code == 500, response.text
    assert response.json()["failed_session_ids"] == [failing]
    assert {key: before[key] for key in RETAINED} == RETAINED and before["feedback"] is not None
    assert _retained_state(failing) == before
    _assert_purged(_retained_state(first))


def test_a_session_left_half_purged_gets_its_event_and_a_receipt_with_zero_counts(client, admin_headers, wiped) -> None:
    session = create_frozen_session(candidate_id="half_purged", status="submitted", final_response=None, policy=POLICY)
    session_id = str(session.id)
    _expire_session(session_id)
    with SessionLocal() as db:
        db.execute(update(SessionModel).where(SessionModel.id == session_id)
                   .values(raw_content_purged_at=datetime.now(timezone.utc) - timedelta(days=1)))
        db.commit()

    response = _purge(client, admin_headers)

    assert response.status_code == 200, response.text
    proof = response.json()["proof"]
    assert [item["session_id"] for item in proof] == [session_id]
    assert proof[0]["final_response_purged"] is False and proof[0]["post_purge_verified"] is True
    assert all(proof[0][key] == 0 for key in (
        "deliverables_purged", "oral_responses_purged", "workspace_dictation_recordings_purged",
        "artifact_revisions_purged", "context_quotes_purged", "llm_call_bodies_purged", "feedback_instances_purged",
        "feedback_chat_messages_purged"))
    [purged] = _purge_events(session_id)
    assert purged["payload"]["content_stores"] == []
    assert purged["payload"]["cleared"] == {
        "final_response": False, "deliverables": 0, "oral_responses": 0, "workspace_dictation_recordings": 0,
        "artifact_revisions": 0, "context_quotes": 0, "llm_call_bodies": 0, "feedback_instances": 0,
        "feedback_chat_messages": 0}
    [receipt] = _receipts(session_id)
    assert receipt["metadata"] == purged["payload"]


def test_a_second_run_writes_no_second_event_or_receipt(client, admin_headers, wiped) -> None:
    session_id = _expired_session("purged_twice")
    _seed_retained_content(session_id)

    first = _purge(client, admin_headers)
    second = _purge(client, admin_headers)

    assert first.json()["purged_session_ids"] == [session_id]
    assert first.json()["proof"][0]["post_purge_verified"] is True
    assert second.status_code == 200, second.text
    assert second.json()["purged_session_ids"] == []
    assert (len(_purge_events(session_id)), len(_receipts(session_id))) == (1, 1)


def test_a_session_voided_after_the_purge_read_it_ends_void_and_purged(client, admin_headers, wiped, monkeypatch) -> None:
    session_id = _expired_session("voided_during_purge")
    real_list = session_repository.list_sessions

    def list_then_void(*args, **kwargs):
        listed = real_list(*args, **kwargs)
        with store.sessions._session_factory() as db:
            assert transition_session_status(db, session_id=session_id, tenant_id="tenant_a",
                                             from_statuses={"submitted"}, to_status="void").applied
            db.commit()
        return listed

    monkeypatch.setattr(session_repository, "list_sessions", list_then_void)
    response = _purge(client, admin_headers)

    assert response.status_code == 200, response.text
    stored = session_repository.get_session(session_id)
    assert (stored.status, stored.final_response) == ("void", None)
    [purged] = _purge_events(session_id)
    assert purged["payload"]["cleared"]["final_response"] is True
    assert len(_receipts(session_id)) == 1
