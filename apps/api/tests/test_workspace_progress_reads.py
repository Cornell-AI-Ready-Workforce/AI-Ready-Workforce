"""HTTP response and PostgreSQL read contracts for a changed workspace poll."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import re
from uuid import uuid4

import pytest
from sqlalchemy import event

from app.db.session import engine
from app.repositories.runtime import session_repository
from app.repositories.store import store
from app.services.candidate_workspace import workspace_service
from app.services.cowork_brief import select_cowork_submission_snapshot
from session_fixture_writes import save_session_in_status
from test_candidate_workspace_api import _append_tool_step, _operation
from test_candidate_workspace_submission import _active_deliverables, _create_session
from workspace_helpers import seed_legacy_workspace_changeset, set_legacy_changeset_status


@contextmanager
def _capture_reads():
    statements = []

    def capture(_conn, _cursor, query, _params, _context, _executemany):
        statements.append(query)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", capture)


@pytest.fixture
def workspace(client, reviewer_headers):
    def create(*, links=3, messages=6):
        session_id = _create_session(client, reviewer_headers)["id"]
        plan, note = _active_deliverables(session_id)
        extra = workspace_service.create_artifact(
            session_id=session_id, artifact_type="report", title="Extra memo",
            content="Opening draft", created_by_actor="candidate",
        )
        for artifact in (plan, note, extra):
            for index in range(links):
                artifact = workspace_service.append_revision(
                    artifact_id=artifact["artifact_id"],
                    base_revision_id=artifact["latest_revision_id"],
                    content=f"Edit {index}", created_by_actor="candidate",
                )
        for index in range(messages):
            request_message = workspace_service.append_message(
                session_id=session_id,
                role="candidate", body=f"Request {index}", created_by_actor="candidate",
            )
        _append_tool_step(
            session_id=session_id, request_message_id=request_message["message_id"],
            assistant_turn_id=str(uuid4()), step_index=0,
            tool_name="read", arguments={"artifact_id": extra["artifact_id"]},
        )
        applied = seed_legacy_workspace_changeset(
            session_id=session_id, summary="Update draft", rationale="Add evidence",
            operations=[_operation(extra, "Include evidence")],
        )
        set_legacy_changeset_status(applied["changeset_id"], "applied")
        seed_legacy_workspace_changeset(
            session_id=session_id, summary="Pending follow-up", rationale="Add detail",
            operations=[_operation(extra, "Add detail")],
        )
        return session_id, plan, note, extra, applied

    return create


def _changed_poll(client, headers, session_id):
    url = f"/v1/sessions/{session_id}/workspace/progress"
    before = client.get(url, headers=headers)
    assert before.status_code == 200, before.text
    workspace_service.append_message(
        session_id=session_id, role="assistant", body="Acknowledged", created_by_actor="assistant",
    )
    with _capture_reads() as statements:
        response = client.get(url, headers={**headers, "If-None-Match": before.headers["etag"]})
    assert response.status_code == 200, response.text
    assert response.headers["etag"] != before.headers["etag"]
    return response.json(), statements


def test_changed_progress_body_matches_original_poll(client, candidate_headers, workspace):
    session_id, plan, note, extra, applied = workspace()
    body, _ = _changed_poll(client, candidate_headers, session_id)

    assert body == {
        "steps": [{"key": applied["changeset_id"], "label": "Update draft", "state": "done", "detail": None}],
        "deliverables": [
            {
                "key": "action_plan",
                "label": "Action plan",
                "selected_artifact_id": plan["artifact_id"],
                "selected_artifact_title": plan["title"],
                "eligible_artifact_ids": [plan["artifact_id"], extra["artifact_id"]],
                "linked_elsewhere": [],
            },
            {
                "key": "stakeholder_note",
                "label": "Stakeholder note",
                "selected_artifact_id": note["artifact_id"],
                "selected_artifact_title": note["title"],
                "eligible_artifact_ids": [note["artifact_id"], extra["artifact_id"]],
                "linked_elsewhere": [],
            },
        ],
        "time_remaining_minutes": None,
        "timebox_deadline_at": None,
        "timebox_remaining_seconds": None,
        "timebox_state": "running",
    }


def test_changed_progress_selects_no_message_or_revision_bodies(client, candidate_headers, workspace):
    session_id, *_ = workspace()
    _, statements = _changed_poll(client, candidate_headers, session_id)

    body_column = re.compile(
        r"\b(?:candidate_workspace_messages(?:_\d+)?\.body"
        r"|candidate_workspace_artifact_revisions(?:_\d+)?\.content)\b"
    )
    body_selects = [
        query for query in statements
        if body_column.search(re.split(r"\s+FROM\s+", query, maxsplit=1)[0])
    ]
    assert not body_selects, f"{len(body_selects)} statements select stored bodies"


def test_changed_progress_statement_count_is_independent_of_history(client, candidate_headers, workspace, record_property):
    small, *_ = workspace(links=1, messages=2)
    large, *_ = workspace(links=9, messages=30)
    _, small_reads = _changed_poll(client, candidate_headers, small)
    _, large_reads = _changed_poll(client, candidate_headers, large)
    record_property("small_statements", len(small_reads))
    record_property("large_statements", len(large_reads))
    assert len(large_reads) == len(small_reads)


def test_submission_snapshot_statement_count_is_independent_of_saves(workspace):
    def select_snapshot(links):
        session_id, *_ = workspace(links=links)
        snapshot = session_repository.get_session(session_id).instrument_snapshot
        events = session_repository.list_events(session_id)
        with _capture_reads() as statements:
            selected = select_cowork_submission_snapshot(
                snapshot, session_id=session_id, tenant_id="tenant_a", events=events)
        assert selected
        return len(statements)

    assert select_snapshot(links=9) == select_snapshot(links=1)


@pytest.mark.parametrize("state, expected_reads", [
    ("active", 1),
    ("submitted", 1),
    ("expired_submitted", 2),
])
def test_changed_progress_event_list_reads(client, candidate_headers, workspace, state, expected_reads):
    session_id, *_ = workspace()
    if state != "active":
        session = session_repository.get_session(session_id)
        updates = {"status": "submitted"}
        if state == "expired_submitted":
            started = datetime.now(timezone.utc) - timedelta(hours=2)
            updates["policy"] = {**session.policy, "time_limit_minutes": 30}
            updates["updated_at"] = started + timedelta(minutes=30)
            session_repository.append_events(
                session_id,
                [
                    {"event_type": "session_started", "occurred_at": started,
                     "payload": {"source": "preflight_accepted"}},
                    {"event_type": "session_submitted", "payload": {"source": "time_expired_freeze"}},
                ],
                producer="session_lifecycle",
            )
        save_session_in_status(session.model_copy(update=updates))
    body, statements = _changed_poll(client, candidate_headers, session_id)
    assert body["timebox_state"] == ("expired" if state == "expired_submitted" else "running")

    event_lists = [
        query for query in statements
        if "FROM event_logs" in query and "ORDER BY event_logs.stream_position" in query
        and "event_logs.event_type IN" not in query
    ]
    assert len(event_lists) == expected_reads


@pytest.mark.parametrize("corruption", ["missing_parent", "seed_content"])
def test_progress_still_rejects_corrupt_lineage(client, candidate_headers, workspace, corruption):
    session_id, plan, *_ = workspace()
    if corruption == "missing_parent":
        revision_id = workspace_service.get_artifact(plan["artifact_id"])["latest_revision_id"]
        change = {"parent_revision_id": None}
    else:
        revision_id = plan["latest_revision_id"]
        # A stored hash still describes the original body, even after corruption.
        change = {"content": "Different from frozen seed"}
    revisions = store.candidate_workspace_artifact_revisions
    revisions[revision_id] = {**revisions[revision_id], **change}
    response = client.get(f"/v1/sessions/{session_id}/workspace/progress", headers=candidate_headers)
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "candidate_workspace_artifact_lineage_corrupt"


@pytest.mark.parametrize("content", ["\x00", "\ud800"], ids=["nul", "lone-surrogate"])
def test_progress_rejects_uncastable_seed_content(client, candidate_headers, workspace, content):
    session_id, plan, *_ = workspace()
    url = f"/v1/sessions/{session_id}/workspace/progress"
    revisions = store.candidate_workspace_artifact_revisions
    latest_id = workspace_service.get_artifact(plan["artifact_id"])["latest_revision_id"]
    seed_id = plan["latest_revision_id"]

    revisions[latest_id] = {**revisions[latest_id], "content": content}
    response = client.get(url, headers=candidate_headers)
    assert response.status_code == 200, response.text

    revisions[seed_id] = {**revisions[seed_id], "content": content}
    response = client.get(url, headers=candidate_headers)
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "candidate_workspace_artifact_lineage_corrupt"
