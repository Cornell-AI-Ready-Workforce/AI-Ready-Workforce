"""SQL budgets for realistic practice and assessment workspace polls (#396)."""
import pytest
from datetime import datetime, timezone

from sqlalchemy import event

from app.db.session import engine
from app.services.candidate_workspace import READ_ONLY_ARTIFACT_STATUSES, workspace_service
from app.repositories.runtime import session_repository
from test_candidate_workspace_api import _create_cowork_session


@pytest.mark.parametrize("assessment_mode", ["practice", "assessment"])
def test_seeded_workspace_poll_query_budgets(client, admin_headers, candidate_headers, monkeypatch, assessment_mode):
    now = datetime(2026, 10, 18, 15, 10, 5, tzinfo=timezone.utc)
    monkeypatch.setattr("app.services.candidate_workspace._now_utc", lambda: now)
    monkeypatch.setattr("app.repositories.session_clock._now", lambda: now)
    session_id = _create_cowork_session(client, admin_headers)["id"]
    session = session_repository.get_session(session_id)
    session_repository.save_session(session.model_copy(update={
        "status": "active", "policy": {**session.policy, "time_limit_minutes": 45, "assessment_mode": assessment_mode},
    }))
    session_repository.append_events(session_id, [{
        "event_type": "session_started", "payload": {"source": "preflight_accepted"},
        "occurred_at": now,
    }], producer="session_lifecycle")
    session_repository.append_events(session_id, [{
        "event_type": "candidate_preflight_acknowledged", "payload": {}, "occurred_at": now,
    }], producer="session_ingest")
    for turn in range(30):
        for role in ("candidate", "assistant"):
            workspace_service.append_message(
                session_id=session_id, role=role, created_by_actor=role,
                body=f"{role} {turn}: " + "Synthetic assessment history. " * 80,
            )
    artifact = next(a for a in workspace_service.list_artifacts(session_id) if a["status"] not in READ_ONLY_ARTIFACT_STATUSES)
    for revision in range(5):
        artifact = workspace_service.append_revision(
            artifact_id=artifact["artifact_id"], base_revision_id=artifact["latest_revision_id"],
            content=f"Revision {revision}\n" + "Synthetic artifact content. " * 160,
            created_by_actor="system",
        )
    budgets = {
        "progress": {"200": 38, "304": 6},
        "conversation": {"200": 24, "304": 4},
        "artifacts": {"200": 8, "304": 4},
    }
    for endpoint in ("progress", "conversation", "artifacts"):
        url = f"/v1/sessions/{session_id}/workspace/{endpoint}"
        warmup = client.get(url, headers=candidate_headers)
        assert warmup.status_code == 200, warmup.text
        for mode in ("200", "304"):
            headers = dict(candidate_headers)
            if mode == "304":
                headers["If-None-Match"] = warmup.headers["etag"]
            statements = []

            def count(conn, cursor, statement, parameters, context, executemany):
                statements.append(statement)

            event.listen(engine, "before_cursor_execute", count)
            try:
                response = client.get(url, headers=headers)
            finally:
                event.remove(engine, "before_cursor_execute", count)
            assert response.status_code == int(mode), response.text
            preflight_queries = 2 if assessment_mode == "assessment" and (endpoint != "progress" or mode == "200") else 0
            assert len(statements) <= budgets[endpoint][mode] + preflight_queries, (endpoint, mode, len(statements))
            if mode == "304":
                assert response.content == b""
                payload_reads = sum("event_logs.payload" in statement for statement in statements)
                assert payload_reads == 0
