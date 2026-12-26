"""candidate-data.zip holds feedback_chat_messages raw, like its other tenant tables (L544). Synthetic data only."""

import io
import json
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4
from zipfile import ZipFile

import pytest
from helpers import create_frozen_session
from retired_rows import MOVES, store_retired_score
from sqlalchemy import select
from test_raw_content_purge_atomicity import _expired_session, _purge, wiped  # noqa: F401 - wiped registers the fixture.

from app.db.session import SessionLocal
from app.models.entities import FeedbackChatMessageModel
from app.models.events import AuditLogModel, PlatformOperatorAuditLogModel
from app.models.memory import MemoryEntryModel
from app.models.sessions import SessionModel
from app.services import platform_operator_exports
from app.services.export_serialization import column_names, records_jsonl, serialized_row
from app.services.retired_score_exports import RetiredScoreRows

MEMBER = "tables/feedback_chat_messages.jsonl"
MARKER = "private-chat-text-5c1d"
NOW = datetime(2026, 11, 1, tzinfo=timezone.utc)


def _chat(*session_ids: str) -> set[tuple[str, str, str]]:
    """A candidate message and an assistant reply in each session; return (session_id, role, text)."""
    seeded = set()
    with SessionLocal.begin() as db:
        for session_id in session_ids:
            for offset, role in enumerate(("candidate", "assistant")):
                text = f"{MARKER} {role} {session_id}"
                db.add(FeedbackChatMessageModel(
                    id=str(uuid4()), tenant_id="tenant_a", session_id=session_id, role=role, text=text,
                    created_at=NOW + timedelta(seconds=offset), llm_call_id=None, status="delivered"))
                seeded.add((session_id, role, text))
    return seeded


def _stored_jsonl() -> bytes:
    """The stored rows in the serialization and order of every other candidate-data table."""
    with SessionLocal() as db:
        rows = db.scalars(select(FeedbackChatMessageModel).order_by(FeedbackChatMessageModel.id)).all()
        return records_jsonl([serialized_row(row) for row in rows])


def _shared_tier(monkeypatch) -> None:
    monkeypatch.setattr(platform_operator_exports, "get_tenant_config",
                        lambda _tenant_id: SimpleNamespace(isolation_tier="shared"))


def test_archive_holds_each_chat_row_raw_in_the_table_layout(client, operator_headers, monkeypatch) -> None:
    sessions = [str(create_frozen_session(candidate_id=f"chat-{index}", status="submitted").id) for index in range(2)]
    seeded = _chat(*sessions)
    _shared_tier(monkeypatch)

    response = client.get("/v1/operator/candidate-data.zip", headers=operator_headers)

    assert response.status_code == 200, response.text
    with ZipFile(io.BytesIO(response.content)) as archive:
        paths = {item["organization_id"]: item["archive_path"]
                 for item in json.loads(archive.read("manifest.json"))["organizations"]}
        body = archive.read(f"{paths['tenant_a']}/{MEMBER}")
        manifest = json.loads(archive.read(f"{paths['tenant_a']}/manifest.json"))
    rows = [json.loads(line) for line in body.splitlines()]
    assert body == _stored_jsonl()
    assert [row["id"] for row in rows] == sorted(row["id"] for row in rows)
    assert {(row["session_id"], row["role"], row["text"]) for row in rows} == seeded
    assert manifest["tables"]["feedback_chat_messages"] == {
        "columns": column_names(FeedbackChatMessageModel, excluded_columns=frozenset()),
        "excluded_credential_columns": [], "row_count": 4}
    assert "score_status" not in manifest["tables"]["feedback_chat_messages"]["columns"]


def test_a_retired_protocol_session_keeps_its_chat_rows_raw(client) -> None:
    session_id = str(create_frozen_session(status="scored").id)
    store_retired_score(session_id, protocol=MOVES)
    seeded = _chat(session_id)

    files = platform_operator_exports.read_tenant_candidate_data("tenant_a")

    [score] = [json.loads(line) for line in files["tables/score_results.jsonl"].splitlines()]
    assert (score["session_id"], score["score_status"]) == (session_id, "scoring_protocol_retired")
    assert files[MEMBER] == _stored_jsonl()
    assert {(row["session_id"], row["role"], row["text"]) for row in map(json.loads, files[MEMBER].splitlines())} == seeded



def test_chat_ids_select_no_memory_or_audit_rows(client) -> None:
    session_id = str(create_frozen_session(status="submitted").id)
    _chat(session_id)
    with SessionLocal.begin() as db:
        chat_ids = set(db.scalars(select(FeedbackChatMessageModel.id)))
        # A session-keyed audit row exports; rows keyed by a chat id under a candidate type must not.
        for resource_id in (session_id, *chat_ids):
            db.add(AuditLogModel(
                id=str(uuid4()), tenant_id="tenant_a", actor_role="system", action="update", resource_type="session",
                resource_id=resource_id, metadata_json={}, prev_hash=uuid4().hex * 2, entry_hash=uuid4().hex * 2,
                created_at=NOW))
        for chat_id in chat_ids:
            db.add(MemoryEntryModel(
                id=str(uuid4()), tenant_id="tenant_a", layer="knowledge", source_entity_type="session_digest",
                source_entity_id=chat_id, source_type="admin_approved", status="active", visibility_scope=["staff"],
                text_content="chat-keyed memory", metadata_json={}, created_at=NOW, updated_at=NOW))

    files = platform_operator_exports.read_tenant_candidate_data("tenant_a")

    audits = [json.loads(line) for line in files["tables/audit_logs.jsonl"].splitlines()]
    memories = [json.loads(line) for line in files["tables/memory_entries.jsonl"].splitlines()]
    assert {row["resource_id"] for row in audits} == {session_id}
    assert not any(row["source_entity_id"] in chat_ids for row in memories)
    assert len(files[MEMBER].splitlines()) == 2


@pytest.mark.usefixtures("wiped")
def test_a_purged_session_exports_its_chat_rows_with_empty_text(client, admin_headers) -> None:
    session_id = _expired_session("purged_chat")
    _chat(session_id)
    before = [json.loads(line) for line in _stored_jsonl().splitlines()]

    purge = _purge(client, admin_headers)
    files = platform_operator_exports.read_tenant_candidate_data("tenant_a")

    assert purge.status_code == 200, purge.text
    assert purge.json()["purged_session_ids"] == [session_id]
    with SessionLocal() as db:
        session = db.get(SessionModel, session_id)
        assert session is not None
        assert (session.final_response, session.raw_content_purged_at is not None) == (None, True)
    # The purge empties text and keeps every other column; the export holds the rows as the purge left them.
    assert files[MEMBER] == _stored_jsonl()
    assert [json.loads(line) for line in files[MEMBER].splitlines()] == [{**row, "text": ""} for row in before]
    assert len(before) == 2 and all(row["text"] for row in before) and MARKER.encode() not in files[MEMBER]


def test_a_failed_chat_read_fails_the_whole_export_without_chat_text(
    client, operator_headers, monkeypatch, caplog,
) -> None:
    _chat(str(create_frozen_session(status="submitted").id))
    _shared_tier(monkeypatch)
    real_table = RetiredScoreRows.table

    def chat_read_fails(self, model, rows, excluded):
        if model is FeedbackChatMessageModel and rows:
            raise RuntimeError(f"chat read failed near {MARKER}")
        return real_table(self, model, rows, excluded)

    monkeypatch.setattr(RetiredScoreRows, "table", chat_read_fails)

    with caplog.at_level(logging.DEBUG):
        response = client.get("/v1/operator/candidate-data.zip", headers=operator_headers)

    assert response.status_code == 503, response.text
    assert MARKER not in response.text
    assert MARKER not in caplog.text and all(MARKER not in str(vars(record)) for record in caplog.records)
    with SessionLocal() as db:
        audits = db.scalars(select(PlatformOperatorAuditLogModel).where(
            PlatformOperatorAuditLogModel.action == "operator_candidate_data_export")).all()
    assert [row.outcome for row in audits] == ["error"]
    assert all(MARKER not in json.dumps(serialized_row(row), default=str) for row in audits)
