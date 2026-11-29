import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session as DBSession

from app.core.security import issue_access_token
from app.db.session import engine
from app.models.workspace import CandidateWorkspaceArtifactRevisionModel

from helpers import create_candidate_workspace_family, create_frozen_session
from workspace_helpers import complete_workspace_changeset, seed_legacy_workspace_changeset, seed_requested_tool_invocation, set_legacy_changeset_status
from app.core.workspace_errors import WorkspaceConflictError
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_tool_invocations import (
    complete_tool_invocation,
    fail_tool_invocation,
    request_tool_invocation,
)
from app.repositories.runtime import case_repository, session_repository
from app.repositories.store import store
from session_fixture_writes import save_session_in_status


def _session(*, candidate_id: str = "candidate_1", policy: dict | None = None) -> str:
    session_policy = {
        "raw_content_opt_in": True,
        "assistant_mode": "assessment_ai_assisted",
        "direct_edit_capability_version": "1.0",
    }
    session_policy.update(policy or {})
    session = create_frozen_session(
        candidate_id=candidate_id,
        policy=session_policy,
        status="active",
    )
    return str(session.id)


def _set_session_status(session_id: str, status: str) -> None:
    session = session_repository.get_session(session_id)
    assert session is not None
    save_session_in_status(session.model_copy(update={"status": status}))


def _operation(artifact: dict, content: str) -> dict:
    return {
        "operation_type": "update_artifact",
        "target_artifact_id": artifact["artifact_id"],
        "target_artifact_type": artifact["artifact_type"],
        "base_revision_id": artifact["latest_revision_id"],
        "operation_payload": {"content": content, "metadata": {"source": "test"}},
        "before_preview": str(artifact["latest_revision"]["content"]),
        "after_preview": content,
        "summary": "Revise memo paragraph",
    }


def _artifact(session_id: str) -> dict:
    return workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="report",
        title="Candidate memo",
        content="Before",
        created_by_actor="candidate",
        metadata={"path": "outputs/candidate-memo.md"},
    )


def test_workspace_lists_do_not_scan_other_sessions(client, monkeypatch):
    session_id = _session()
    other_id = _session()
    artifact = _artifact(session_id)
    _artifact(other_id)
    message = workspace_service.append_message(
        session_id=session_id, role="candidate", body="Target message", created_by_actor="candidate",
    )
    workspace_service.append_message(
        session_id=other_id, role="candidate", body="Other message", created_by_actor="candidate",
    )

    def reject_scan():
        raise AssertionError("workspace must not scan all sessions")

    monkeypatch.setattr(store.candidate_workspace_artifacts, "values", reject_scan)
    monkeypatch.setattr(store.candidate_workspace_messages, "values", reject_scan)
    assert [row["artifact_id"] for row in workspace_service.list_artifacts(session_id)] == [artifact["artifact_id"]]
    assert [row["message_id"] for row in workspace_service.list_messages(session_id)] == [message["message_id"]]


def test_changeset_decision_and_active_routes_are_removed(client, candidate_headers):
    session_id = _session()
    root = f"/v1/sessions/{session_id}/workspace/changesets"
    assert client.get(f"{root}/active", headers=candidate_headers).status_code == 404
    for action in ("allow", "deny"):
        assert client.post(
            f"{root}/{session_id}/{action}", headers=candidate_headers
        ).status_code == 404


def test_restore_appends_history_replays_and_conflicts_without_direct_edit(client, candidate_headers):
    session_id = _session(policy={"direct_edit_capability_version": None})
    original = _artifact(session_id)
    current = workspace_service.append_revision(
        artifact_id=original["artifact_id"], base_revision_id=original["latest_revision_id"],
        content="AI revision", created_by_actor="system",
    )
    root = f"/v1/sessions/{session_id}/workspace/artifacts/{original['artifact_id']}/revisions"
    url = f"{root}/{original['latest_revision_id']}/restore"
    payload = {
        "base_revision_id": current["latest_revision_id"],
        "base_content_hash": current["latest_revision"]["content_hash"],
        "client_save_id": str(uuid4()),
    }
    response = client.post(url, headers=candidate_headers, json=payload)
    assert response.status_code == 201, response.text
    revision = response.json()["artifact"]["latest_revision"]
    assert revision["content"] == "Before"
    assert revision["revision_number"] == 3
    assert revision["parent_revision_id"] == current["latest_revision_id"]
    assert revision["creation_reason"] == "candidate_restore"
    assert revision["created_by_actor"] == "candidate"
    assert revision["created_by_subject"] == "candidate_1"
    events = session_repository.list_events(session_id)
    assert events[-1]["event_type"] == "artifact_revision_restored"
    assert events[-1]["payload"]["restored_from_revision_id"] == original["latest_revision_id"]
    assert events[-1]["actor"] == "candidate"
    assert client.post(url, headers=candidate_headers, json=payload).json() == response.json()
    assert session_repository.list_events(session_id) == events
    history = client.get(root, headers=candidate_headers).json()["items"]
    assert [item["content"] for item in history] == ["Before", "AI revision", "Before"]
    conflict = client.post(url, headers=candidate_headers, json={**payload, "client_save_id": str(uuid4())})
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "stale_base_revision"
    assert conflict.json()["current_revision"]["revision_id"] == revision["revision_id"]
    changed_request = client.post(
        f"{root}/{current['latest_revision_id']}/restore", headers=candidate_headers, json=payload,
    )
    assert changed_request.status_code == 409
    assert changed_request.json()["detail"] == "client_save_id_conflict"


@pytest.mark.parametrize("refusal,expected", [
    ("submitted", "candidate_workspace_mutation_closed"),
    ("read_only", "artifact_read_only"),
    ("unchanged", "artifact_content_unchanged"),
    ("purged", "artifact_content_purged"),
])
def test_restore_refuses_unavailable_content_without_writes(client, candidate_headers, refusal, expected):
    session_id = _session()
    artifact = _artifact(session_id)
    original_revision = artifact["latest_revision_id"]
    if refusal != "unchanged":
        artifact = workspace_service.append_revision(
            artifact_id=artifact["artifact_id"], base_revision_id=original_revision,
            content="Current", created_by_actor="system",
        )
    if refusal == "submitted":
        _set_session_status(session_id, "submitted")
    elif refusal == "read_only":
        row = store.candidate_workspace_artifacts[artifact["artifact_id"]]
        store.candidate_workspace_artifacts[artifact["artifact_id"]] = {**row, "status": "read_only"}
    elif refusal == "purged":
        row = store.candidate_workspace_artifact_revisions[original_revision]
        store.candidate_workspace_artifact_revisions[original_revision] = {
            **row, "content": None, "content_purged_at": datetime.now(timezone.utc),
        }
    events = session_repository.list_events(session_id)
    history = workspace_service.list_revisions(artifact["artifact_id"])
    response = client.post(
        f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}/revisions/{original_revision}/restore",
        headers=candidate_headers, json={
            "base_revision_id": artifact["latest_revision_id"],
            "base_content_hash": artifact["latest_revision"]["content_hash"],
            "client_save_id": str(uuid4()),
        },
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == expected
    assert workspace_service.list_revisions(artifact["artifact_id"]) == history
    assert session_repository.list_events(session_id) == events


@pytest.mark.parametrize("source", ["missing", "other_artifact"])
def test_restore_missing_source_returns_404_without_writes(client, candidate_headers, source):
    session_id = _session()
    artifact = _artifact(session_id)
    source_id = str(uuid4()) if source == "missing" else _artifact(session_id)["latest_revision_id"]
    history = workspace_service.list_revisions(artifact["artifact_id"])
    events = session_repository.list_events(session_id)
    response = client.post(
        f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}/revisions/{source_id}/restore",
        headers=candidate_headers,
        json={
            "base_revision_id": artifact["latest_revision_id"],
            "base_content_hash": artifact["latest_revision"]["content_hash"],
            "client_save_id": str(uuid4()),
        },
    )
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "revision_not_found"
    assert workspace_service.list_revisions(artifact["artifact_id"]) == history
    assert session_repository.list_events(session_id) == events


def test_save_missing_current_revision_keeps_409(client, candidate_headers):
    session_id = _session()
    artifact = _artifact(session_id)
    row = store.candidate_workspace_artifacts[artifact["artifact_id"]]
    store.candidate_workspace_artifacts[artifact["artifact_id"]] = {
        **row, "latest_revision_id": str(uuid4()),
    }
    response = client.post(
        f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}/revisions",
        headers=candidate_headers,
        json={
            "base_revision_id": artifact["latest_revision_id"],
            "base_content_hash": artifact["latest_revision"]["content_hash"],
            "content": "Candidate update", "client_save_id": str(uuid4()),
        },
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "revision_not_found"


def test_conversation_changed_artifacts_uses_applied_revisions(
    client, candidate_headers, reviewer_headers, monkeypatch,
):
    session_id = _session()
    artifact = _artifact(session_id)
    request_id = _post_message(client, candidate_headers, session_id, "Revise and add a file.")
    complete_workspace_changeset(
        session_id=session_id, request_message_id=request_id,
        summary="Revise and add", rationale="Requested files.",
        operations=[
            _operation(artifact, "After"),
            {"operation_type": "create_artifact", "operation_payload": {
                "artifact_type": "text", "title": "New file", "content": "New content",
                "metadata": {"path": "outputs/new.md"},
            }},
        ],
    )
    other_artifact = _artifact(_session())
    loaded_revision_ids = set()
    listed_sessions = []
    original_list_artifacts = workspace_service.list_artifacts

    def capture_revision(_session, row):
        if isinstance(row, CandidateWorkspaceArtifactRevisionModel):
            loaded_revision_ids.add(row.revision_id)

    def list_artifacts(session_id):
        listed_sessions.append(session_id)
        return original_list_artifacts(session_id)

    monkeypatch.setattr(workspace_service, "list_artifacts", list_artifacts)
    url = f"/v1/sessions/{session_id}/workspace/conversation"
    event.listen(DBSession, "loaded_as_persistent", capture_revision)
    try:
        response = client.get(url, headers=candidate_headers)
    finally:
        event.remove(DBSession, "loaded_as_persistent", capture_revision)
    assert other_artifact["latest_revision_id"] not in loaded_revision_ids
    assert artifact["latest_revision_id"] in loaded_revision_ids
    assert listed_sessions == [session_id]
    assert client.get(url, headers=reviewer_headers).status_code == 403
    other_token = issue_access_token(
        role="candidate", user_id="candidate_2", tenant_id="tenant_a",
    ).access_token
    assert client.get(url, headers={"Authorization": f"Bearer {other_token}"}).status_code == 404
    assert response.status_code == 200, response.text
    changed = next(item for item in response.json()["items"] if item["kind"] == "change_set")["changed_artifacts"]
    by_id = {item["artifact_id"]: item for item in changed}
    assert by_id[artifact["artifact_id"]] == {
        "artifact_id": artifact["artifact_id"], "path": "Candidate memo", "created": False,
    }
    created = next(item for item in changed if item["created"])
    assert created["path"] == "outputs/new.md"
    assert workspace_service.get_artifact(created["artifact_id"])["latest_revision"]["content"] == "New content"


def test_legacy_changeset_states_render(client, candidate_headers):
    session_id = _session()
    artifact = _artifact(session_id)
    states = ("pending", "denied", "superseded", "stale", "allowed")
    for state in states:
        request_id = _post_message(client, candidate_headers, session_id, f"Historical {state} request.")
        row = _seed_linked_changeset(session_id=session_id, request_message_id=request_id, artifact=artifact)
        row["status"] = state
        store.candidate_workspace_change_sets[row["changeset_id"]] = row
        if state == "denied":
            set_legacy_changeset_status(row["changeset_id"], "denied")
    _set_session_status(session_id, "submitted")
    events = session_repository.list_events(session_id)

    response = client.get(f"/v1/sessions/{session_id}/workspace/conversation", headers=candidate_headers)
    assert response.status_code == 200, response.text
    items = [item for item in response.json()["items"] if item["kind"] == "change_set"]
    assert [item["changeset"]["status"] for item in items] == list(states)
    assert [item["display_state"] for item in items] == ["awaiting_approval", "not_applied", "replaced", "stale", "applying"]
    assert session_repository.list_events(session_id) == events


def _post_message(
    client,
    candidate_headers: dict[str, str],
    session_id: str,
    instruction: str,
) -> str:
    response = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=candidate_headers,
        json={
            "body": instruction,
            "metadata": {"interaction_type": "ask"},
        },
    )
    assert response.status_code == 201
    return response.json()["message_id"]


def _assistant_turn_event(
    event_type: str,
    assistant_turn_id: str,
    request_message_id: str,
    **extra_payload: object,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "assistant_turn_id": assistant_turn_id,
        "request_message_id": request_message_id,
    }
    if event_type in {"assistant_turn_started", "assistant_turn_retry_requested"}:
        payload["candidate_id"] = "candidate_1"
    payload.update(extra_payload)
    return {"event_type": event_type, "payload": payload}


def _append_tool_step(
    *,
    session_id: str,
    request_message_id: str,
    assistant_turn_id: str,
    step_index: int,
    tool_name: str,
    arguments: dict,
    error_code: str | None = None,
) -> None:
    invocation_id = str(
        uuid5(
            NAMESPACE_URL,
            f"aiw:test-candidate-workspace-tool:{assistant_turn_id}:{step_index}",
        )
    )
    provider_tool_call_id = f"provider:{assistant_turn_id}:{step_index}"
    request_tool_invocation(
        invocation_id=invocation_id,
        tenant_id="tenant_a",
        session_id=session_id,
        assistant_turn_id=assistant_turn_id,
        request_message_id=request_message_id,
        step_index=step_index,
        provider_tool_call_id=provider_tool_call_id,
        tool_name=tool_name,
        arguments=arguments,
    )
    if error_code is None:
        complete_tool_invocation(invocation_id, result={"ok": True})
    else:
        fail_tool_invocation(invocation_id, error_code=error_code)


def _seed_linked_changeset(
    *,
    session_id: str,
    request_message_id: str,
    artifact: dict,
    after: str = "After",
    supersede_pending: bool = False,
) -> dict:
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_changeset_prepare_requested",
                "payload": {
                    "actor_type": "candidate",
                    "request_message_id": request_message_id,
                    "instruction_length": 14,
                },
            }
        ],
        producer="assistant_changeset",
    )
    changeset = seed_legacy_workspace_changeset(
        session_id=session_id,
        summary="Revise memo paragraph",
        rationale="Candidate requested a reviewable revision.",
        operations=[_operation(artifact, after)],
        supersede_pending=supersede_pending,
    )
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_changeset_prepare_completed",
                "payload": {
                    "actor_type": "ai_assistant",
                    "request_message_id": request_message_id,
                    "changeset_id": changeset["changeset_id"],
                    "operation_count": 1,
                },
            }
        ],
        producer="assistant_changeset",
    )
    return changeset


def test_candidate_reads_session_runtime_profile(client, candidate_headers):
    session_id = _session()

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/runtime-profile",
        headers=candidate_headers,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["profile_id"] == "candidate-python-data-v1"
    assert payload["display_name"] == "Candidate Python data runtime"
    assert payload["network_egress"] == "deny_by_default"
    assert {"pandas", "numpy", "duckdb"} <= set(payload["python_packages"])
    assert {"python", "uv"} <= set(payload["cli_tools"])
    assert payload["resource_limits"]["memory"] == "512m"


def test_candidate_reads_artifact_after_submission_without_extending_evidence_stream(
    client,
    candidate_headers,
):
    session_id = _session()
    artifact = _artifact(session_id)
    _set_session_status(session_id, "submitted")
    before_events = session_repository.list_events(session_id)

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}",
        headers=candidate_headers,
    )

    assert response.status_code == 200
    assert response.json()["latest_revision"]["content"] == "Before"
    assert session_repository.list_events(session_id) == before_events


@pytest.mark.parametrize("trigger", ["candidate", "assistant_update"])
def test_candidate_opening_active_artifact_appends_one_content_free_event(
    client,
    candidate_headers,
    trigger,
):
    session_id = _session()
    artifact = _artifact(session_id)

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}",
        headers=candidate_headers,
        params={"open_trigger": trigger} if trigger == "assistant_update" else {},
    )
    history = client.get(
        f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}/revisions",
        headers=candidate_headers,
    )

    assert response.status_code == 200
    assert history.status_code == 200
    opened = [
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "workspace_artifact_opened"
    ]
    assert len(opened) == 1
    assert opened[0]["payload"]["artifact_id"] == artifact["artifact_id"]
    assert opened[0]["payload"]["trigger"] == trigger
    assert opened[0]["payload"]["revision_id"] == artifact["latest_revision_id"]
    assert opened[0]["payload"]["revision_number"] == artifact["latest_revision"]["revision_number"]
    assert opened[0]["payload"]["content_hash"] == artifact["latest_revision"][
        "content_hash"
    ]
    assert "content" not in opened[0]["payload"]


@pytest.mark.parametrize('prior_assistant', [False, True])
def test_starting_suggestion_is_accepted_and_recorded_in_message_event(client, candidate_headers, prior_assistant):
    session_id = _session()
    if prior_assistant:
        workspace_service.append_message(session_id=session_id, role='assistant', body='Ready.', created_by_actor='assistant')
    response = client.post(f"/v1/sessions/{session_id}/workspace/messages", headers=candidate_headers,
        json={"body": "Briefly describe each attached source in 1-2 sentences",
              "metadata": {"interaction_type": "starting_suggestion"}})
    assert response.status_code == 201, response.text
    event = next(event for event in session_repository.list_events(session_id)
                 if event['event_type'] == 'workspace_message_appended' and event['payload']['role'] == 'candidate')
    assert event['payload']['interaction_type'] == 'starting_suggestion'
    assert event['payload']['message_id'] == response.json()['message_id']


@pytest.mark.parametrize('view_mode', ['preview', 'source', 'history'])
@pytest.mark.parametrize('closed', [False, True])
def test_artifact_view_records_exact_revision_only_while_session_is_open(client, candidate_headers, view_mode, closed):
    session_id = _session()
    artifact = _artifact(session_id)
    if closed:
        _set_session_status(session_id, 'submitted')
    before = session_repository.list_events(session_id)
    response = client.post(f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}/views",
        headers=candidate_headers, json={'view_mode': view_mode, 'revision_id': artifact['latest_revision_id']})
    assert response.status_code == 204, response.text
    events = session_repository.list_events(session_id)
    if closed:
        assert events == before
    else:
        assert len(events) == len(before) + 1
        assert events[-1]['event_type'] == 'workspace_artifact_viewed'
        assert events[-1]['actor'] == 'candidate'
        assert events[-1]['producer'] == 'candidate_workspace'
        assert events[-1]['payload'] == dict(artifact_id=artifact['artifact_id'],
            revision_id=artifact['latest_revision_id'], revision_number=artifact['latest_revision']['revision_number'],
            view_mode=view_mode, content_hash=artifact['latest_revision']['content_hash'])


@pytest.mark.parametrize('invalid', ['mode', 'revision', 'missing_revision', 'artifact', 'session'])
def test_artifact_view_rejects_invalid_or_foreign_references(client, candidate_headers, invalid):
    session_id = _session()
    artifact = _artifact(session_id)
    other = _artifact(_session() if invalid == 'session' else session_id)
    artifact_id = other['artifact_id'] if invalid == 'session' else str(uuid4()) if invalid == 'artifact' else artifact['artifact_id']
    before = session_repository.list_events(session_id)
    response = client.post(f"/v1/sessions/{session_id}/workspace/artifacts/{artifact_id}/views",
        headers=candidate_headers, json={'view_mode': 'invalid' if invalid == 'mode' else 'preview',
            'revision_id': other['latest_revision_id'] if invalid == 'revision' else
                           str(uuid4()) if invalid == 'missing_revision' else artifact['latest_revision_id']})
    assert response.status_code == (422 if invalid == 'mode' else 404), response.text
    assert session_repository.list_events(session_id) == before


def test_workspace_artifact_detail_reads_event_log_once(
    client,
    candidate_headers,
):
    session_id = _session(policy={"assessment_mode": "assessment", "time_limit_minutes": 45})
    artifact = _artifact(session_id)
    session_repository.append_candidate_preflight_events(
        session_id,
        [{"event_type": "candidate_preflight_acknowledged", "payload": {}}],
        defer_timebox_until_tour=True,
    )
    session_repository.append_events(
        session_id,
        [{"event_type": "session_timebox_started", "payload": {"source": "tour_completed"}}],
        producer="session_lifecycle",
    )
    statements = []

    def count_statement(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", count_statement)
    try:
        response = client.get(
            f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}",
            headers=candidate_headers,
        )
    finally:
        event.remove(engine, "before_cursor_execute", count_statement)

    assert response.status_code == 200
    assert (
        sum(
            "FROM event_logs" in statement and "ORDER BY event_logs.stream_position ASC" in statement
            for statement in statements
        )
        == 1
    )


def test_workspace_artifact_revisions_do_not_scan_all_revisions(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    artifact = _artifact(session_id)
    updated = workspace_service.append_revision(
        artifact_id=artifact["artifact_id"],
        base_revision_id=artifact["latest_revision_id"],
        content=artifact["latest_revision"]["content"],
        created_by_actor="candidate",
    )
    _artifact(session_id)
    other_session_id = _session()
    _artifact(other_session_id)

    def fail_full_table_scan():
        raise AssertionError("revision history must use an artifact-filtered lookup")

    monkeypatch.setattr(store.candidate_workspace_artifact_revisions, "values", fail_full_table_scan)
    loaded_revision_ids = set()

    def capture_revision(_session, instance):
        if isinstance(instance, CandidateWorkspaceArtifactRevisionModel):
            loaded_revision_ids.add(instance.revision_id)

    event.listen(DBSession, "loaded_as_persistent", capture_revision)
    try:
        response = client.get(
            f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}/revisions",
            headers=candidate_headers,
        )
    finally:
        event.remove(DBSession, "loaded_as_persistent", capture_revision)

    assert response.status_code == 200
    revision_ids = [artifact["latest_revision_id"], updated["latest_revision_id"]]
    assert [row["revision_id"] for row in response.json()["items"]] == revision_ids
    assert [row["revision_number"] for row in response.json()["items"]] == [1, 2]
    assert loaded_revision_ids == set(revision_ids)
    assert (
        client.get(
            f"/v1/sessions/{other_session_id}/workspace/artifacts/{artifact['artifact_id']}/revisions",
            headers=candidate_headers,
        ).status_code
        == 404
    )


def test_candidate_saves_artifact_revision_and_replays_idempotently(
    client,
    candidate_headers,
    admin_headers,
):
    session_id = _session()
    artifact = _artifact(session_id)
    request_body = {
        "base_revision_id": artifact["latest_revision_id"],
        "base_content_hash": artifact["latest_revision"]["content_hash"],
        "content": "Candidate-authored revision",
        "client_save_id": "c80b916d-21ce-4a37-9e53-261e5cae989a",
    }

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}/revisions",
        headers=candidate_headers,
        json=request_body,
    )

    assert response.status_code == 201, response.text
    payload = response.json()
    assert payload["artifact"]["latest_revision"]["content"] == "Candidate-authored revision"
    assert payload["artifact"]["latest_revision"]["created_by_subject"] == "candidate_1"
    assert payload["artifact"]["latest_revision"]["creation_reason"] == "candidate_save"
    saved_revision_id = payload["artifact"]["latest_revision_id"]
    before_events = session_repository.list_events(session_id)

    replay = client.post(
        f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}/revisions",
        headers=candidate_headers,
        json=request_body,
    )
    assert replay.status_code == 201, replay.text
    assert replay.json()["artifact"]["latest_revision_id"] == saved_revision_id
    assert session_repository.list_events(session_id) == before_events

    reviewer_history = client.get(
        f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}/revisions",
        headers=admin_headers,
    )
    assert reviewer_history.status_code == 200
    assert reviewer_history.json()["items"][-1]["created_by_subject"] is None


def test_candidate_save_conflict_returns_comparison_body_and_dedupes_event(
    client,
    candidate_headers,
):
    session_id = _session()
    artifact = _artifact(session_id)
    workspace_service.append_revision(
        artifact_id=artifact["artifact_id"],
        base_revision_id=artifact["latest_revision_id"],
        content="Latest saved version",
        created_by_actor="assistant",
    )
    request_body = {
        "base_revision_id": artifact["latest_revision_id"],
        "base_content_hash": artifact["latest_revision"]["content_hash"],
        "content": "Your draft",
        "client_save_id": "b95f37c0-29e8-4d48-bacb-fc2f00c9aecd",
    }

    for _attempt in range(2):
        response = client.post(
            f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}/revisions",
            headers=candidate_headers,
            json=request_body,
        )
        assert response.status_code == 409, response.text
        assert response.json()["error_code"] == "stale_base_revision"
        assert response.json()["current_revision"]["content"] == "Latest saved version"

    conflicts = [
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "artifact_save_conflicted"
    ]
    assert len(conflicts) == 1
    assert conflicts[0]["actor"] == "candidate"
    assert "content" not in conflicts[0]["payload"]


def test_candidate_save_rejects_read_only_and_submitted_artifacts(
    client,
    candidate_headers,
):
    for artifact_status, submitted in (("read_only", False), ("active", True)):
        session_id = _session()
        artifact = workspace_service.create_artifact(
            session_id=session_id,
            artifact_type="report",
            title="Candidate memo",
            content="Before",
            created_by_actor="system",
            status=artifact_status,
        )
        if submitted:
            _set_session_status(session_id, "submitted")
        response = client.post(
            f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}/revisions",
            headers=candidate_headers,
            json={
                "base_revision_id": artifact["latest_revision_id"],
                "base_content_hash": artifact["latest_revision"]["content_hash"],
                "content": "After",
                "client_save_id": "97d159a9-8a10-4285-9f56-2b190a587064",
            },
        )
        assert response.status_code == 409, response.text
        expected = "candidate_workspace_mutation_closed" if submitted else "artifact_read_only"
        assert response.json()["detail"] == expected


def test_candidate_workspace_write_routes_reject_submitted_session(
    client,
    candidate_headers,
):
    for action in (
        "message",
        "selection",
    ):
        session_id = _session(policy={"workspace_runtime": "candidate_workspace"})
        artifact = _artifact(session_id)
        instruction = "Please revise the memo."
        _post_message(
            client,
            candidate_headers,
            session_id,
            instruction,
        )
        _set_session_status(session_id, "submitted")
        before_events = session_repository.list_events(session_id)
        before_revision_id = artifact["latest_revision_id"]

        if action == "message":
            response = client.post(
                f"/v1/sessions/{session_id}/workspace/messages",
                headers=candidate_headers,
                json={"body": "Post-submit message."},
            )
        elif action == "selection":
            response = client.put(
                f"/v1/sessions/{session_id}/workspace/deliverables/action_plan/selection",
                headers=candidate_headers,
                json={"artifact_id": artifact["artifact_id"]},
            )
        assert response.status_code == 409, (action, response.text)
        assert response.json()["detail"] == "candidate_workspace_mutation_closed"
        assert session_repository.list_events(session_id) == before_events
        assert workspace_service.get_artifact(artifact["artifact_id"])[
            "latest_revision_id"
        ] == before_revision_id


def test_candidate_workspace_message_rejects_closed_or_unknown_session_statuses(
    client,
    candidate_headers,
):
    for terminal_status, expected_status in (
        ("submitted", 409),
        ("scored", 409),
        ("void", 410),
        ("expired", 409),
        ("future_terminal", 409),
    ):
        session_id = _session()
        _set_session_status(session_id, terminal_status)
        before_events = session_repository.list_events(session_id)

        response = client.post(
            f"/v1/sessions/{session_id}/workspace/messages",
            headers=candidate_headers,
            json={"body": "Mutation after the assessment is closed."},
        )

        assert response.status_code == expected_status
        if expected_status == 409:
            assert response.json()["detail"] == "candidate_workspace_mutation_closed"
        assert session_repository.list_events(session_id) == before_events


def test_conversation_reads_historical_chat_event_and_applied_receipt_in_place(
    client,
    candidate_headers,
):
    session_id = _session()
    artifact = _artifact(session_id)
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the memo.",
    )
    changeset = _seed_linked_changeset(
        session_id=session_id,
        request_message_id=request_message_id,
        artifact=artifact,
    )

    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "changeset_chat_opened",
                "payload": {
                    "changeset_id": changeset["changeset_id"],
                    "summary": changeset["summary"],
                    "status": changeset["status"],
                    "operation_count": len(changeset["operations"]),
                    "supersedes_changeset_id": changeset["supersedes_changeset_id"],
                },
            }
        ],
        producer="candidate_workspace",
    )

    discussing = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )
    assert discussing.status_code == 200
    discussing_item = discussing.json()["items"][1]
    assert discussing_item["display_state"] == "discussion_open"
    assert discussing_item["chat_opened_at"] == session_repository.list_events(session_id)[-1]["occurred_at"]
    original_stream_position = discussing_item["stream_position"]

    set_legacy_changeset_status(changeset["changeset_id"], "applied")

    reloaded = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )
    assert reloaded.status_code == 200
    applied_item = reloaded.json()["items"][1]
    assert applied_item["display_state"] == "applied"
    assert applied_item["stream_position"] == original_stream_position
    assert applied_item["chat_opened_at"] == discussing_item["chat_opened_at"]
    assert applied_item["changeset"]["status"] == "applied"


@pytest.mark.parametrize(
    ("assistant_persona", "filename"),
    [(None, "candidate-memo.md"), ("generic_v3", "session_submitted stage_2.md")],
    ids=["legacy", "v3_completed"],
)
def test_conversation_projects_ordered_turn_steps_before_terminal_message(
    client,
    candidate_headers,
    assistant_persona,
    filename,
):
    if assistant_persona == "generic_v3":
        from test_assistant_persona_v3 import _v3_session

        session_id = str(_v3_session().id)
    else:
        session_id = _session()
    artifact = _artifact(session_id)
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Inspect the workspace before answering.",
    )
    assistant_turn_id = "turn-with-visible-tool-activity"
    session_repository.append_events(
        session_id,
        [
            _assistant_turn_event(
                "assistant_turn_started",
                assistant_turn_id,
                request_message_id,
            )
        ],
        producer="assistant",
    )
    for step_index, (tool_name, arguments) in enumerate(
        [
            ("read", {"artifact_id": artifact["artifact_id"]}),
            ("glob", {"pattern": "outputs/*"}),
            ("grep", {"query": "recommendation"}),
            ("shell", {"command": "python -c 'print(1)'"}),
            ("write", {"files": [{"path": f"outputs/{filename}"}]}),
            (
                "todo",
                {
                    "items": [
                        {"id": "inspect", "label": "Inspect", "status": "completed"}
                    ]
                },
            ),
        ]
    ):
        _append_tool_step(
            session_id=session_id,
            request_message_id=request_message_id,
            assistant_turn_id=assistant_turn_id,
            step_index=step_index,
            tool_name=tool_name,
            arguments=arguments,
        )
    terminal_message = workspace_service.append_message(
        session_id=session_id,
        role="assistant",
        body="The workspace review is complete.",
        created_by_actor="ai_assistant",
        metadata={"assistant_turn_id": assistant_turn_id},
    )
    session_repository.append_events(
        session_id,
        [
            _assistant_turn_event(
                "assistant_turn_completed",
                assistant_turn_id,
                request_message_id,
                outcome_kind="assistant_message",
                assistant_message_id=terminal_message["message_id"],
            )
        ],
        producer="assistant",
    )

    zero_step_request_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Answer without inspecting files.",
    )
    zero_step_turn_id = "turn-zero-tools"
    session_repository.append_events(
        session_id,
        [
            _assistant_turn_event(
                "assistant_turn_started",
                zero_step_turn_id,
                zero_step_request_id,
            )
        ],
        producer="assistant",
    )
    _append_tool_step(
        session_id=session_id,
        request_message_id=zero_step_request_id,
        assistant_turn_id=zero_step_turn_id,
        step_index=0,
        tool_name="todo",
        arguments={
            "items": [
                {"id": "answer", "label": "Answer", "status": "completed"}
            ]
        },
    )
    zero_step_message = workspace_service.append_message(
        session_id=session_id,
        role="assistant",
        body="No file review was needed.",
        created_by_actor="ai_assistant",
        metadata={"assistant_turn_id": zero_step_turn_id},
    )
    session_repository.append_events(
        session_id,
        [
            _assistant_turn_event(
                "assistant_turn_completed",
                zero_step_turn_id,
                zero_step_request_id,
                outcome_kind="assistant_message",
                assistant_message_id=zero_step_message["message_id"],
            )
        ],
        producer="assistant",
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 200, response.text
    items = response.json()["items"]
    turn_items = [item for item in items if item["kind"] == "assistant_turn"]
    assert [[step["label"] for step in item["steps"]] for item in turn_items] == [
        ["Read candidate-memo.md", "Searched the workspace", "Searched the workspace",
         "Ran a read-only command", f"Proposed changes to {filename}", "Planned work"],
        ["Planned work"],
    ]
    turn_index = items.index(turn_items[0])
    assert items[turn_index + 1]["kind"] == "message"
    assert items[turn_index + 1]["message"]["message_id"] == terminal_message["message_id"]
    assert items[-1]["message"]["message_id"] == zero_step_message["message_id"]


@pytest.mark.parametrize(
    ("assistant_persona", "tool_name", "arguments", "expected_label"),
    [
        (
            None,
            "shell",
            {"command": "python -c 'raise SystemExit(1)'"},
            "Ran a read-only command — failed",
        ),
        (
            "generic_v3",
            "write",
            {"files": [{"path": "outputs/session_submitted stage_2.md"}]},
            "Proposed changes to session_submitted stage_2.md — failed",
        ),
    ],
    ids=["legacy", "v3_failed"],
)
def test_conversation_projects_failed_tool_step_before_failure_receipt(
    client,
    candidate_headers,
    assistant_persona,
    tool_name,
    arguments,
    expected_label,
):
    if assistant_persona == "generic_v3":
        from test_assistant_persona_v3 import _v3_session

        session_id = str(_v3_session().id)
    else:
        session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Run the read-only check.",
    )
    assistant_turn_id = "turn-with-failed-tool-activity"
    session_repository.append_events(
        session_id,
        [
            _assistant_turn_event(
                "assistant_turn_started",
                assistant_turn_id,
                request_message_id,
            )
        ],
        producer="assistant",
    )
    _append_tool_step(
        session_id=session_id,
        request_message_id=request_message_id,
        assistant_turn_id=assistant_turn_id,
        step_index=0,
        tool_name=tool_name,
        arguments=arguments,
        error_code="assistant_workspace_tool_failed",
    )
    session_repository.append_events(
        session_id,
        [
            _assistant_turn_event(
                "assistant_turn_failed",
                assistant_turn_id,
                request_message_id,
                error_code="assistant_workspace_tool_failed",
            )
        ],
        producer="assistant",
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert [item["kind"] for item in items] == ["message", "assistant_turn", "assistant_failure"]
    assert [(step["kind"], step["label"]) for step in items[1]["steps"]] == [("tool", expected_label)]
    assert items[1]["steps"][0]["ended_at"] is not None


def test_conversation_omits_candidate_policy_leak_from_tool_step(
    client,
    candidate_headers,
):
    session_id = _session()
    workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="source",
        title="Internal notes",
        content="Visible source content",
        created_by_actor="system",
        metadata={"path": "sources/hidden rubric.md"},
        status="source",
    )
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Inspect the notes.",
    )
    assistant_turn_id = "turn-policy-path"
    session_repository.append_events(
        session_id,
        [
            _assistant_turn_event(
                "assistant_turn_started",
                assistant_turn_id,
                request_message_id,
            )
        ],
        producer="assistant",
    )
    _append_tool_step(
        session_id=session_id,
        request_message_id=request_message_id,
        assistant_turn_id=assistant_turn_id,
        step_index=0,
        tool_name="read",
        arguments={"path": "sources/hidden rubric.md"},
    )
    terminal_message = workspace_service.append_message(
        session_id=session_id,
        role="assistant",
        body="The source review is complete.",
        created_by_actor="ai_assistant",
        metadata={"assistant_turn_id": assistant_turn_id},
    )
    session_repository.append_events(
        session_id,
        [
            _assistant_turn_event(
                "assistant_turn_completed",
                assistant_turn_id,
                request_message_id,
                outcome_kind="assistant_message",
                assistant_message_id=terminal_message["message_id"],
            )
        ],
        producer="assistant",
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 200, response.text
    turn = next(item for item in response.json()["items"] if item["kind"] == "assistant_turn")
    assert [step["label"] for step in turn["steps"]] == ["Read a file"]
    assert "hidden rubric" not in response.text.lower()


def test_conversation_projects_terminal_assistant_failure_as_retryable_receipt(
    client,
    candidate_headers,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the memo.",
    )
    assistant_turn_id = "turn-provider-failure"
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_turn_started",
                "payload": {
                    "actor_type": "ai_assistant",
                    "assistant_turn_id": assistant_turn_id,
                    "request_message_id": request_message_id,
                    "candidate_id": "candidate_1",
                },
            },
        ],
        producer="assistant",
    )
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_changeset_prepare_requested",
                "payload": {
                    "actor_type": "ai_assistant",
                    "assistant_turn_id": assistant_turn_id,
                    "request_message_id": request_message_id,
                    "instruction_length": 16,
                },
            },
            {
                "event_type": "assistant_changeset_prepare_failed",
                "payload": {
                    "actor_type": "ai_assistant",
                    "assistant_turn_id": assistant_turn_id,
                    "request_message_id": request_message_id,
                    "error_code": "assistant_turn_provider_unavailable",
                },
            },
        ],
        producer="assistant_changeset",
    )
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_turn_failed",
                "payload": {
                    "actor_type": "ai_assistant",
                    "assistant_turn_id": assistant_turn_id,
                    "request_message_id": request_message_id,
                    "error_code": "assistant_turn_provider_unavailable",
                },
            },
        ],
        producer="assistant",
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 200, response.text
    assert response.json()["active_turn"] is None
    assert [item["kind"] for item in response.json()["items"]] == ["message", "assistant_turn", "assistant_failure"]
    assert response.json()["items"][2] == {
        "kind": "assistant_failure", "stream_position": 5,
        "occurred_at": session_repository.list_events(session_id)[-1]["occurred_at"],
        "request_message_id": request_message_id, "assistant_turn_id": assistant_turn_id,
        "error_code": "assistant_turn_provider_unavailable", "can_retry": True,
    }


@pytest.mark.parametrize(("age_seconds", "session_status"), [
    (899, "active"), (900, "active"), (901, "active"),
    (901, "submitted"),
])
def test_conversation_settles_orphan_after_reload_at_ttl(
    client,
    candidate_headers,
    monkeypatch,
    age_seconds,
    session_status,
):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(
        "app.services.candidate_workspace_turn.lifecycle._now_utc",
        lambda: now,
    )
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the memo.",
    )
    assistant_turn_id = "turn-in-flight"
    session_repository.append_events(
        session_id,
        [{
            **_assistant_turn_event("assistant_turn_started", assistant_turn_id, request_message_id),
            "occurred_at": now - timedelta(seconds=age_seconds),
        }],
        producer="assistant",
    )
    before_events = session_repository.list_events(session_id)
    started_event = before_events[-1]
    _set_session_status(session_id, session_status)

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 200, response.text
    expected = {
        "request_message_id": request_message_id, "assistant_turn_id": assistant_turn_id,
        "started_at": started_event["occurred_at"], "progress": {"steps": []},
    } if age_seconds < 900 else None
    assert response.json()["active_turn"] == expected
    failures = [item for item in response.json()["items"] if item["kind"] == "assistant_failure"]
    if age_seconds < 900:
        assert failures == []
        assert session_repository.list_events(session_id) == before_events
    else:
        assert len(failures) == 1
        assert failures[0]["assistant_turn_id"] == assistant_turn_id
        assert failures[0]["request_message_id"] == request_message_id
        assert failures[0]["error_code"] == (
            "assistant_turn_orphaned" if session_status == "active" else "candidate_workspace_mutation_closed"
        )
        assert failures[0]["can_retry"] is True
        assert len(session_repository.list_events(session_id)) == len(before_events) + 1


def test_conversation_projects_ordered_committed_tool_steps_on_active_turn(
    client,
    candidate_headers,
):
    session_id = _session()
    artifact = _artifact(session_id)
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Inspect the memo and draft the requested revision.",
    )
    assistant_turn_id = "turn-in-flight-with-activity"
    session_repository.append_events(
        session_id,
        [
            _assistant_turn_event(
                "assistant_turn_started",
                assistant_turn_id,
                request_message_id,
            )
        ],
        producer="assistant",
    )
    for step_index, (tool_name, arguments) in enumerate(
        [
            ("read", {"artifact_id": artifact["artifact_id"]}),
            (
                "edit",
                {
                    "changes": [
                        {
                            "path": "outputs/candidate-memo.md",
                            "old_text": "Before",
                            "new_text": "After",
                        }
                    ]
                },
            ),
            ("grep", {"query": "recommendation"}),
        ]
    ):
        _append_tool_step(
            session_id=session_id,
            request_message_id=request_message_id,
            assistant_turn_id=assistant_turn_id,
            step_index=step_index,
            tool_name=tool_name,
            arguments=arguments,
        )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 200, response.text
    assert [step["label"] for step in response.json()["active_turn"]["progress"]["steps"]] == [
        "Read candidate-memo.md", "Proposed changes to candidate-memo.md", "Searched the workspace"]
    # A repair/purge can change invocation arguments without appending an event.
    from sqlalchemy import update
    from app.db.session import SessionLocal
    from app.models.workspace import CandidateWorkspaceToolInvocationModel

    with SessionLocal() as db:
        db.execute(update(CandidateWorkspaceToolInvocationModel).where(
            CandidateWorkspaceToolInvocationModel.session_id == session_id,
            CandidateWorkspaceToolInvocationModel.step_index == 0,
        ).values(arguments={}))
        db.commit()
    changed = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers={**candidate_headers, "If-None-Match": response.headers["etag"]},
    )
    assert changed.status_code == 200, changed.text
    assert changed.headers["etag"] != response.headers["etag"]
    assert changed.json()["active_turn"]["progress"]["steps"][0]["label"] == "Read a file"


def test_conversation_projects_requested_tool_row_before_its_event(
    client,
    candidate_headers,
):
    session_id = _session()
    artifact = _artifact(session_id)
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Inspect the memo and draft the requested revision.",
    )
    assistant_turn_id = "turn-next-step-pending"
    session_repository.append_events(
        session_id,
        [
            _assistant_turn_event(
                "assistant_turn_started",
                assistant_turn_id,
                request_message_id,
            )
        ],
        producer="assistant",
    )
    _append_tool_step(
        session_id=session_id,
        request_message_id=request_message_id,
        assistant_turn_id=assistant_turn_id,
        step_index=0,
        tool_name="read",
        arguments={"artifact_id": artifact["artifact_id"]},
    )
    seed_requested_tool_invocation(
        invocation_id="next-step-before-event-invocation",
        tenant_id="tenant_a",
        session_id=session_id,
        assistant_turn_id=assistant_turn_id,
        request_message_id=request_message_id,
        step_index=1,
        provider_tool_call_id="provider:next-step-before-event",
        tool_name="edit",
        arguments={
            "changes": [
                {
                    "path": "outputs/candidate-memo.md",
                    "old_text": "Before",
                    "new_text": "After",
                }
            ]
        },
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 200, response.text
    steps = response.json()["active_turn"]["progress"]["steps"]
    assert [(step["label"], step["ended_at"] is None) for step in steps] == [
        ("Read candidate-memo.md", False), ("Drafting changes", True)]


def test_conversation_projects_requested_tool_step_before_completion_on_active_turn(
    client,
    candidate_headers,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Check the workspace.",
    )
    assistant_turn_id = "turn-in-flight-requested-step"
    session_repository.append_events(
        session_id,
        [
            _assistant_turn_event(
                "assistant_turn_started",
                assistant_turn_id,
                request_message_id,
            )
        ],
        producer="assistant",
    )
    invocation_id = "in-flight-requested-invocation"
    provider_tool_call_id = "provider:in-flight-requested-step"
    seed_requested_tool_invocation(
        invocation_id=invocation_id,
        tenant_id="tenant_a",
        session_id=session_id,
        assistant_turn_id=assistant_turn_id,
        request_message_id=request_message_id,
        step_index=0,
        provider_tool_call_id=provider_tool_call_id,
        tool_name="shell",
        arguments={"command": "python -c 'print(1)'"},
    )
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_workspace_tool_requested",
                "payload": {
                    "assistant_turn_id": assistant_turn_id,
                    "request_message_id": request_message_id,
                    "assistant_tool_invocation_id": invocation_id,
                    "provider_tool_call_id": provider_tool_call_id,
                    "step_index": 0,
                    "tool_name": "shell",
                },
            }
        ],
        producer="assistant",
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 200, response.text
    steps = response.json()["active_turn"]["progress"]["steps"]
    assert [(step["label"], step["ended_at"]) for step in steps] == [("Checking workspace", None)]


def test_active_turn_progress_never_exposes_reviewer_scoring_policy_text(
    client,
    candidate_headers,
):
    session_id = _session()
    artifact = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="source",
        title="Internal evidence",
        content="Visible source content",
        created_by_actor="system",
        metadata={
            "path": "sources/reviewer-scoring-rubric-model-confidence.md"
        },
        status="source",
    )
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Inspect the source.",
    )
    assistant_turn_id = "turn-in-flight-policy-safe"
    session_repository.append_events(
        session_id,
        [
            _assistant_turn_event(
                "assistant_turn_started",
                assistant_turn_id,
                request_message_id,
            )
        ],
        producer="assistant",
    )
    _append_tool_step(
        session_id=session_id,
        request_message_id=request_message_id,
        assistant_turn_id=assistant_turn_id,
        step_index=0,
        tool_name="read",
        arguments={"artifact_id": artifact["artifact_id"]},
    )
    _append_tool_step(
        session_id=session_id,
        request_message_id=request_message_id,
        assistant_turn_id=assistant_turn_id,
        step_index=1,
        tool_name="write",
        arguments={
            "summary": "Apply reviewer-only scoring rubric guidance",
            "rationale": "Expose model confidence",
            "files": [],
        },
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 200, response.text
    steps = response.json()["active_turn"]["progress"]["steps"]
    assert [step["label"] for step in steps] == ["Read a file", "Drafted changes"]
    serialized = json.dumps(steps).lower()
    assert all(
        forbidden not in serialized
        for forbidden in ("scoring", "rubric", "confidence", "reviewer")
    )


def test_conversation_clears_active_turn_when_assistant_turn_completes(
    client,
    candidate_headers,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the memo.",
    )
    assistant_turn_id = "turn-completed"
    session_repository.append_events(
        session_id,
        [
            _assistant_turn_event(
                "assistant_turn_started", assistant_turn_id, request_message_id
            ),
            _assistant_turn_event(
                "assistant_turn_completed", assistant_turn_id, request_message_id
            ),
        ],
        producer="assistant",
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 200, response.text
    assert response.json()["active_turn"] is None


def test_conversation_projects_retry_start_as_active_with_retry_link(
    client,
    candidate_headers,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the memo.",
    )
    failed_turn_id = "turn-failed"
    retry_turn_id = "turn-retry-in-flight"
    session_repository.append_events(
        session_id,
        [
            _assistant_turn_event(
                "assistant_turn_started", failed_turn_id, request_message_id
            ),
            _assistant_turn_event(
                "assistant_turn_failed",
                failed_turn_id,
                request_message_id,
                error_code="assistant_turn_provider_unavailable",
            ),
            _assistant_turn_event(
                "assistant_turn_retry_requested",
                retry_turn_id,
                request_message_id,
                retry_of_assistant_turn_id=failed_turn_id,
            ),
            _assistant_turn_event(
                "assistant_turn_started", retry_turn_id, request_message_id
            ),
        ],
        producer="assistant",
    )
    started_event = session_repository.list_events(session_id)[-1]

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 200, response.text
    assert response.json()["active_turn"] == {
        "request_message_id": request_message_id, "assistant_turn_id": retry_turn_id,
        "started_at": started_event["occurred_at"], "progress": {"steps": []},
        "retry_of_assistant_turn_id": failed_turn_id,
    }


def test_conversation_has_no_active_turn_without_assistant_start(
    client,
    candidate_headers,
):
    session_id = _session()
    _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the memo.",
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 200, response.text
    assert response.json()["active_turn"] is None


def test_conversation_projects_pre_start_cancel_as_stopped_turn(
    client,
    candidate_headers,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the memo.",
    )
    assistant_turn_id = str(
        uuid5(
            NAMESPACE_URL,
            f"aiw:candidate-workspace-assistant-turn:{session_id}:{request_message_id}",
        )
    )
    cancelled_at = "2026-09-02T12:52:05.567000+00:00"
    session_repository.append_events(
        session_id,
        [
            _assistant_turn_event(
                "assistant_turn_cancelled",
                assistant_turn_id,
                request_message_id,
                cancelled_at=cancelled_at,
                stage="pre_start",
            )
        ],
        producer="assistant",
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["active_turn"] is None
    stopped_at = "2026-09-02T12:52:05.567000Z"
    assert body["items"][1:] == [{
        "kind": "assistant_turn", "stream_position": 2, "assistant_turn_id": assistant_turn_id,
        "request_message_id": request_message_id, "started_at": stopped_at, "ended_at": stopped_at,
        "outcome": "stopped", "steps": [],
    }]


def test_conversation_projects_retry_pre_start_cancel_as_stopped_turn(
    client,
    candidate_headers,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the memo.",
    )
    failed_turn_id = "failed-turn-before-retry-pre-start-cancel"
    retry_turn_id = str(
        uuid5(
            NAMESPACE_URL,
            "aiw:candidate-workspace-assistant-turn-retry:"
            f"{session_id}:{request_message_id}:{failed_turn_id}",
        )
    )
    cancelled_at = "2026-09-02T12:52:05.567000+00:00"
    session_repository.append_events(
        session_id,
        [
            _assistant_turn_event(
                "assistant_turn_started",
                failed_turn_id,
                request_message_id,
            ),
            _assistant_turn_event(
                "assistant_turn_failed",
                failed_turn_id,
                request_message_id,
                error_code="assistant_turn_provider_unavailable",
            ),
            _assistant_turn_event(
                "assistant_turn_retry_requested",
                retry_turn_id,
                request_message_id,
                retry_of_assistant_turn_id=failed_turn_id,
            ),
            _assistant_turn_event(
                "assistant_turn_cancelled",
                retry_turn_id,
                request_message_id,
                cancelled_at=cancelled_at,
                stage="pre_start",
                retry_of_assistant_turn_id=failed_turn_id,
            ),
        ],
        producer="assistant",
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["active_turn"] is None
    assert [item["kind"] for item in body["items"]] == ["message", "assistant_turn", "assistant_failure", "assistant_turn"]
    stopped_at = "2026-09-02T12:52:05.567000Z"
    assert body["items"][-1] == {
        "kind": "assistant_turn", "stream_position": 5, "assistant_turn_id": retry_turn_id,
        "request_message_id": request_message_id, "started_at": stopped_at, "ended_at": stopped_at,
        "outcome": "stopped", "steps": [],
    }


def test_conversation_moves_retry_action_to_latest_failed_attempt(
    client,
    candidate_headers,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the memo.",
    )
    first_turn_id = "turn-first-failure"
    retry_turn_id = "turn-retry-failure"
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_turn_started",
                "payload": {
                    "assistant_turn_id": first_turn_id,
                    "request_message_id": request_message_id,
                    "candidate_id": "candidate_1",
                },
            },
            {
                "event_type": "assistant_turn_failed",
                "payload": {
                    "assistant_turn_id": first_turn_id,
                    "request_message_id": request_message_id,
                    "error_code": "assistant_turn_provider_unavailable",
                },
            },
        ],
        producer="assistant",
    )
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_turn_retry_requested",
                "payload": {
                    "request_message_id": request_message_id,
                    "retry_of_assistant_turn_id": first_turn_id,
                    "assistant_turn_id": retry_turn_id,
                    "candidate_id": "candidate_1",
                },
            }
        ],
        producer="assistant",
    )
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_turn_started",
                "payload": {
                    "assistant_turn_id": retry_turn_id,
                    "request_message_id": request_message_id,
                    "candidate_id": "candidate_1",
                },
            },
            {
                "event_type": "assistant_turn_failed",
                "payload": {
                    "assistant_turn_id": retry_turn_id,
                    "request_message_id": request_message_id,
                    "error_code": "assistant_todo_invalid",
                },
            },
        ],
        producer="assistant",
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 200, response.text
    failures = [
        item
        for item in response.json()["items"]
        if item["kind"] == "assistant_failure"
    ]
    assert [item["assistant_turn_id"] for item in failures] == [
        first_turn_id,
        retry_turn_id,
    ]
    assert [item["can_retry"] for item in failures] == [False, True]


def test_conversation_fails_closed_for_two_active_assistant_turns(
    client,
    candidate_headers,
):
    session_id = _session()
    first_request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the memo.",
    )
    second_request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Check the schedule.",
    )
    session_repository.append_events(
        session_id,
        [
            _assistant_turn_event(
                "assistant_turn_started",
                "first-active-turn",
                first_request_message_id,
            ),
            _assistant_turn_event(
                "assistant_turn_started",
                "second-active-turn",
                second_request_message_id,
            ),
        ],
        producer="assistant",
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "candidate_workspace_conversation_malformed"


def test_conversation_fails_closed_for_cross_candidate_assistant_turn(
    client,
    candidate_headers,
):
    session_id = _session(candidate_id="candidate_1")
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the memo.",
    )
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_turn_started",
                "payload": {
                    "assistant_turn_id": "cross-candidate-turn",
                    "request_message_id": request_message_id,
                    "candidate_id": "candidate_2",
                },
            },
            {
                "event_type": "assistant_turn_failed",
                "payload": {
                    "assistant_turn_id": "cross-candidate-turn",
                    "request_message_id": request_message_id,
                    "error_code": "assistant_turn_provider_unavailable",
                },
            },
        ],
        producer="assistant",
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "candidate_workspace_conversation_malformed"


def test_conversation_fails_closed_for_cross_candidate_retry_claim(
    client,
    candidate_headers,
):
    session_id = _session(candidate_id="candidate_1")
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the memo.",
    )
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_turn_started",
                "payload": {
                    "assistant_turn_id": "failed-turn",
                    "request_message_id": request_message_id,
                    "candidate_id": "candidate_1",
                },
            },
            {
                "event_type": "assistant_turn_failed",
                "payload": {
                    "assistant_turn_id": "failed-turn",
                    "request_message_id": request_message_id,
                    "error_code": "assistant_turn_provider_unavailable",
                },
            },
        ],
        producer="assistant",
    )
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_turn_retry_requested",
                "payload": {
                    "request_message_id": request_message_id,
                    "retry_of_assistant_turn_id": "failed-turn",
                    "assistant_turn_id": "retry-turn",
                    "candidate_id": "candidate_2",
                },
            }
        ],
        producer="assistant",
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "candidate_workspace_conversation_malformed"


def test_conversation_fails_closed_for_unclaimed_second_assistant_attempt(
    client,
    candidate_headers,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the memo.",
    )
    events = []
    for assistant_turn_id in ("first-turn", "unclaimed-second-turn"):
        events.extend(
            [
                {
                    "event_type": "assistant_turn_started",
                    "payload": {
                        "assistant_turn_id": assistant_turn_id,
                        "request_message_id": request_message_id,
                        "candidate_id": "candidate_1",
                    },
                },
                {
                    "event_type": "assistant_turn_failed",
                    "payload": {
                        "assistant_turn_id": assistant_turn_id,
                        "request_message_id": request_message_id,
                        "error_code": "assistant_turn_provider_unavailable",
                    },
                },
            ]
        )
    session_repository.append_events(
        session_id,
        events,
        producer="assistant",
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "candidate_workspace_conversation_malformed"


def test_conversation_projects_denied_replaced_and_apply_failed_receipts(
    client,
    candidate_headers,
):
    denied_session_id = _session()
    denied_artifact = _artifact(denied_session_id)
    denied_request_id = _post_message(
        client, candidate_headers, denied_session_id, "Deny this proposal."
    )
    denied_changeset = _seed_linked_changeset(
        session_id=denied_session_id,
        request_message_id=denied_request_id,
        artifact=denied_artifact,
    )
    set_legacy_changeset_status(denied_changeset["changeset_id"], "denied")
    denied_items = client.get(
        f"/v1/sessions/{denied_session_id}/workspace/conversation",
        headers=candidate_headers,
    ).json()["items"]
    assert denied_items[1]["display_state"] == "not_applied"

    replaced_session_id = _session()
    replaced_artifact = _artifact(replaced_session_id)
    first_request_id = _post_message(
        client, candidate_headers, replaced_session_id, "Prepare a first revision."
    )
    first = _seed_linked_changeset(
        session_id=replaced_session_id,
        request_message_id=first_request_id,
        artifact=replaced_artifact,
        after="First revision",
    )
    second_request_id = _post_message(
        client, candidate_headers, replaced_session_id, "Prepare a replacement revision."
    )
    second = _seed_linked_changeset(
        session_id=replaced_session_id,
        request_message_id=second_request_id,
        artifact=replaced_artifact,
        after="Replacement revision",
        supersede_pending=True,
    )
    replaced_items = client.get(
        f"/v1/sessions/{replaced_session_id}/workspace/conversation",
        headers=candidate_headers,
    ).json()["items"]
    change_items = [item for item in replaced_items if item["kind"] == "change_set"]
    assert [item["changeset"]["changeset_id"] for item in change_items] == [
        first["changeset_id"],
        second["changeset_id"],
    ]
    assert [item["display_state"] for item in change_items] == [
        "replaced",
        "awaiting_approval",
    ]

    failed_session_id = _session()
    failed_artifact = _artifact(failed_session_id)
    failed_request_id = _post_message(
        client, candidate_headers, failed_session_id, "Prepare a stale revision."
    )
    failed_changeset = _seed_linked_changeset(
        session_id=failed_session_id,
        request_message_id=failed_request_id,
        artifact=failed_artifact,
    )
    workspace_service.append_revision(
        artifact_id=failed_artifact["artifact_id"],
        base_revision_id=failed_artifact["latest_revision_id"],
        content="Candidate update",
        created_by_actor="candidate",
    )
    set_legacy_changeset_status(failed_changeset["changeset_id"], "apply_failed", error_code="stale_base_revision")
    failed_items = client.get(
        f"/v1/sessions/{failed_session_id}/workspace/conversation",
        headers=candidate_headers,
    ).json()["items"]
    assert failed_items[1]["display_state"] == "apply_failed"
    assert failed_items[1]["changeset"]["apply_error_code"] == "stale_base_revision"


def test_conversation_fails_closed_for_unlinked_changeset(client, candidate_headers):
    session_id = _session()
    artifact = _artifact(session_id)
    seed_legacy_workspace_changeset(
        session_id=session_id,
        summary="Unlinked proposal",
        rationale="This direct row has no request-message linkage.",
        operations=[_operation(artifact, "After")],
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "candidate_workspace_conversation_malformed"


def test_conversation_fails_closed_when_changeset_precedes_linked_prepare_request(
    client,
    candidate_headers,
):
    session_id = _session()
    artifact = _artifact(session_id)
    request_message_id = _post_message(
        client, candidate_headers, session_id, "Prepare an ordered proposal."
    )
    changeset = seed_legacy_workspace_changeset(
        session_id=session_id,
        summary="Out-of-order proposal",
        rationale="The create event was appended before its prepare request.",
        operations=[_operation(artifact, "After")],
    )
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "assistant_changeset_prepare_requested",
                "payload": {"request_message_id": request_message_id},
            },
            {
                "event_type": "assistant_changeset_prepare_completed",
                "payload": {
                    "request_message_id": request_message_id,
                    "changeset_id": changeset["changeset_id"],
                },
            },
        ],
        producer="assistant_changeset",
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "candidate_workspace_conversation_malformed"


def test_candidate_posts_message_and_reads_ordered_thread(client, candidate_headers):
    session_id = _session()

    created = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=candidate_headers,
        json={"body": "What does the kickoff email need to cover?"},
    )
    assert created.status_code == 201
    message = created.json()
    assert message["role"] == "candidate"
    assert message["created_by_actor"] == "candidate"
    assert message["seq"] == 1

    workspace_service.append_message(
        session_id=session_id,
        role="assistant",
        body="Cover the award terms, the kickoff date, and the compliance caveat.",
        created_by_actor="ai_assistant",
    )

    listed = client.get(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=candidate_headers,
    )
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert [item["seq"] for item in items] == [1, 2]
    assert [item["role"] for item in items] == ["candidate", "assistant"]


def test_candidate_answers_an_agent_question_with_one_persisted_option(client, candidate_headers):
    session_id = _session()
    question = workspace_service.append_message(
        session_id=session_id,
        role="assistant",
        body="Which direction should I use?",
        created_by_actor="ai_assistant",
        metadata={
            "interaction_type": "question",
            "question": {
                "prompt": "Which direction should I use?",
                "options": [
                    {"id": "concise", "label": "Keep it concise"},
                    {"id": "detailed", "label": "Add more detail"},
                ],
                "allow_free_text": False,
            },
        },
    )

    created = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=candidate_headers,
        json={
            "body": "Keep it concise",
            "metadata": {
                "interaction_type": "question_answer",
                "question_message_id": question["message_id"],
                "selected_option_id": "concise",
                "free_text": None,
            },
        },
    )

    assert created.status_code == 201
    assert created.json()["metadata"] == {
        "interaction_type": "question_answer",
        "question_message_id": question["message_id"],
        "selected_option_id": "concise",
        "free_text": None,
    }

    identical_retry = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=candidate_headers,
        json={
            "body": "Keep it concise",
            "metadata": {
                "interaction_type": "question_answer",
                "question_message_id": question["message_id"],
                "selected_option_id": "concise",
                "free_text": None,
            },
        },
    )
    assert identical_retry.status_code == 201
    assert identical_retry.json()["message_id"] == created.json()["message_id"]

    repeated = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=candidate_headers,
        json={
            "body": "Add more detail",
            "metadata": {
                "interaction_type": "question_answer",
                "question_message_id": question["message_id"],
                "selected_option_id": "detailed",
                "free_text": None,
            },
        },
    )
    assert repeated.status_code == 409
    assert "assistant_question_already_answered" in repeated.text


def test_candidate_question_answer_accepts_open_artifact_context(
    client,
    candidate_headers,
):
    session_id = _session()
    question = workspace_service.append_message(
        session_id=session_id,
        role="assistant",
        body="Which direction should I use?",
        created_by_actor="ai_assistant",
        metadata={
            "interaction_type": "question",
            "question": {
                "prompt": "Which direction should I use?",
                "options": [
                    {"id": "concise", "label": "Keep it concise"},
                    {"id": "detailed", "label": "Add more detail"},
                ],
                "allow_free_text": False,
            },
        },
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=candidate_headers,
        json={
            "body": "Keep it concise",
            "metadata": {
                "interaction_type": "question_answer",
                "question_message_id": question["message_id"],
                "selected_option_id": "concise",
                "free_text": None,
                "open_artifact_path": "outputs/candidate-memo.md",
            },
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["metadata"]["open_artifact_path"] == (
        "outputs/candidate-memo.md"
    )


def test_candidate_question_answer_check_and_append_is_atomic(client):
    session_id = _session()
    question = workspace_service.append_message(
        session_id=session_id,
        role="assistant",
        body="Which direction should I use?",
        created_by_actor="ai_assistant",
        metadata={
            "interaction_type": "question",
            "question": {
                "prompt": "Which direction should I use?",
                "options": [
                    {"id": "concise", "label": "Keep it concise"},
                    {"id": "detailed", "label": "Add more detail"},
                ],
                "allow_free_text": False,
            },
        },
    )
    metadata = {
        "interaction_type": "question_answer",
        "question_message_id": question["message_id"],
        "selected_option_id": "concise",
        "free_text": None,
    }

    def answer_once(_index):
        return workspace_service.append_message(
            session_id=session_id,
            role="candidate",
            body="Keep it concise",
            created_by_actor="candidate",
            metadata=metadata,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        answers = list(pool.map(answer_once, range(2)))

    assert answers[0]["message_id"] == answers[1]["message_id"]
    assert [
        event["payload"]["message_id"]
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "workspace_message_appended"
    ] == [question["message_id"], answers[0]["message_id"]]
    assert [
        message["role"] for message in workspace_service.list_messages(session_id)
    ] == ["assistant", "candidate"]


def test_candidate_question_answer_fails_closed_on_invalid_linkage(client, candidate_headers):
    session_id = _session()
    other_session_id = _session()
    local_question = workspace_service.append_message(
        session_id=session_id,
        role="assistant",
        body="Which direction should I use?",
        created_by_actor="ai_assistant",
        metadata={
            "interaction_type": "question",
            "question": {
                "prompt": "Which direction should I use?",
                "options": [
                    {"id": "concise", "label": "Keep it concise"},
                    {"id": "detailed", "label": "Add more detail"},
                ],
                "allow_free_text": False,
            },
        },
    )
    question = workspace_service.append_message(
        session_id=other_session_id,
        role="assistant",
        body="Which direction should I use?",
        created_by_actor="ai_assistant",
        metadata={
            "interaction_type": "question",
            "question": {
                "prompt": "Which direction should I use?",
                "options": [
                    {"id": "concise", "label": "Keep it concise"},
                    {"id": "detailed", "label": "Add more detail"},
                ],
                "allow_free_text": False,
            },
        },
    )

    invalid_payloads = [
        {
            "body": "Keep it concise",
            "metadata": {
                "interaction_type": "question_answer",
                "question_message_id": question["message_id"],
                "selected_option_id": "concise",
                "free_text": None,
            },
        },
        {
            "body": "Unsupported option",
            "metadata": {
                "interaction_type": "question_answer",
                "question_message_id": "missing-question",
                "selected_option_id": "unknown",
                "free_text": None,
            },
        },
        {
            "body": "Both",
            "metadata": {
                "interaction_type": "question_answer",
                "question_message_id": "missing-question",
                "selected_option_id": "concise",
                "free_text": "custom answer",
            },
        },
        {
            "body": "Wrong body for the selected option",
            "metadata": {
                "interaction_type": "question_answer",
                "question_message_id": local_question["message_id"],
                "selected_option_id": "concise",
                "free_text": None,
            },
        },
        {
            "body": "Custom answer",
            "metadata": {
                "interaction_type": "question_answer",
                "question_message_id": local_question["message_id"],
                "selected_option_id": None,
                "free_text": "Custom answer",
            },
        },
        {
            "body": "Keep it concise",
            "metadata": {
                "interaction_type": "question_answer",
                "question_message_id": local_question["message_id"],
                "selected_option_id": "concise",
                "free_text": None,
                "unexpected_context": "not allowed",
            },
        },
    ]

    for payload in invalid_payloads:
        response = client.post(
            f"/v1/sessions/{session_id}/workspace/messages",
            headers=candidate_headers,
            json=payload,
        )
        assert response.status_code == 409
        assert "assistant_question_answer_invalid" in response.text


def test_candidate_answers_agent_question_with_allowed_free_text(client, candidate_headers):
    session_id = _session()
    question = workspace_service.append_message(
        session_id=session_id,
        role="assistant",
        body="What constraint should I account for?",
        created_by_actor="ai_assistant",
        metadata={
            "interaction_type": "question",
            "question": {
                "prompt": "What constraint should I account for?",
                "options": [
                    {"id": "timeline", "label": "Timeline"},
                    {"id": "budget", "label": "Budget"},
                ],
                "allow_free_text": True,
            },
        },
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=candidate_headers,
        json={
            "body": "The reviewer is unavailable on Friday.",
            "metadata": {
                "interaction_type": "question_answer",
                "question_message_id": question["message_id"],
                "selected_option_id": None,
                "free_text": "The reviewer is unavailable on Friday.",
            },
        },
    )

    assert response.status_code == 201
    assert response.json()["metadata"]["free_text"] == "The reviewer is unavailable on Friday."


@pytest.mark.parametrize("interaction_type", ["question", "tool_result", "change_request"])
def test_candidate_cannot_persist_reserved_or_unknown_message_interactions(
    client,
    candidate_headers,
    interaction_type,
):
    session_id = _session()

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=candidate_headers,
        json={
            "body": "Poisoned message",
            "metadata": {
                "interaction_type": interaction_type,
                "question": {
                    "prompt": "Poisoned message",
                    "options": [
                        {"id": "one", "label": "One"},
                        {"id": "two", "label": "Two"},
                    ],
                    "allow_free_text": False,
                },
            },
        },
    )

    assert response.status_code == 409
    assert "candidate_workspace_message_interaction_invalid" in response.text
    assert workspace_service.list_messages(session_id) == []


def test_workspace_message_post_rejects_reviewer_and_empty_body(
    client, candidate_headers, reviewer_headers
):
    session_id = _session()

    forbidden = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=reviewer_headers,
        json={"body": "reviewer cannot post"},
    )
    assert forbidden.status_code == 403

    empty = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=candidate_headers,
        json={"body": "   "},
    )
    assert empty.status_code == 409
    assert "message_body_required" in empty.text


def test_workspace_progress_endpoint_returns_derived_steps(client, candidate_headers):
    session_id = _session()

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        headers=candidate_headers,
    )
    assert response.status_code == 200
    assert response.json()["steps"] == []
    assert response.json()["time_remaining_minutes"] is None

    artifact = _artifact(session_id)
    changeset = complete_workspace_changeset(
        session_id=session_id,
        summary="Add verified evidence note",
        rationale="Record the candidate-approved improvement.",
        operations=[_operation(artifact, "After")],
    )

    applied = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        headers=candidate_headers,
    )
    assert applied.status_code == 200
    assert applied.json()["steps"] == [
        {
            "key": changeset["changeset_id"],
            "label": "Add verified evidence note",
            "state": "done",
            "detail": None,
        }
    ]


def test_workspace_progress_derives_time_remaining_from_first_session_started_event(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session(policy={"time_limit_minutes": 30})
    started_at = datetime(2026, 7, 29, 12, 0, tzinfo=timezone.utc)
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "session_started",
                "payload": {"source": "preflight_accepted"},
                "occurred_at": started_at,
            },
            {
                "event_type": "session_started",
                "payload": {"source": "preflight_accepted"},
                "occurred_at": started_at + timedelta(minutes=15),
            },
        ],
        producer="session_lifecycle",
    )
    monkeypatch.setattr(
        "app.services.candidate_workspace._now_utc",
        lambda: started_at + timedelta(minutes=29, seconds=1),
        raising=False,
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        headers=candidate_headers,
    )

    assert response.status_code == 200, response.text
    assert response.json()["time_remaining_minutes"] == 1


def test_workspace_progress_clamps_expired_time_remaining_to_zero(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session(policy={"time_limit_minutes": 30})
    started_at = datetime(2026, 7, 29, 12, 0, tzinfo=timezone.utc)
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "session_started",
                "payload": {"source": "preflight_accepted"},
                "occurred_at": started_at,
            }
        ],
        producer="session_lifecycle",
    )
    monkeypatch.setattr(
        "app.services.candidate_workspace._now_utc",
        lambda: started_at + timedelta(minutes=45),
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        headers=candidate_headers,
    )

    assert response.status_code == 200, response.text
    assert response.json()["time_remaining_minutes"] == 0


def test_workspace_progress_rejects_timed_session_without_start_event(
    client,
    candidate_headers,
):
    session_id = _session(policy={"time_limit_minutes": 30})

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        headers=candidate_headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "candidate_workspace_session_started_missing"


def test_workspace_progress_rejects_malformed_session_start_event(
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session(policy={"time_limit_minutes": 30})
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "session_started",
                "payload": {"source": "preflight_accepted"},
            }
        ],
        producer="session_lifecycle",
    )
    serialize = store.session_events._serialize

    def bad_start(row):
        data = serialize(row)
        if row.session_id == session_id and row.event_type == "session_started":
            data["occurred_at"] = "not-a-timestamp"
        return data

    monkeypatch.setattr(store.session_events, "_serialize", bad_start)

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        headers=candidate_headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "candidate_workspace_session_started_malformed"


def test_workspace_progress_rejects_invalid_time_limit(client, candidate_headers):
    for invalid_limit in (0, -1, "30", True, 1.5):
        session_id = _session(policy={"time_limit_minutes": invalid_limit})

        response = client.get(
            f"/v1/sessions/{session_id}/workspace/progress",
            headers=candidate_headers,
        )

        assert response.status_code == 409
        assert response.json()["detail"] == "candidate_workspace_time_limit_invalid"


# --- Cowork brief snapshot at session creation (WS10 B1; D26 / D14.1) -------------


def _create_cowork_session(client, admin_headers) -> dict:
    family = create_candidate_workspace_family()
    response = client.post(
        "/v1/sessions",
        headers=admin_headers,
        json={
            "task_family_id": str(family.id),
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": False, "workspace_runtime": "candidate_workspace"},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_create_session_snapshots_cowork_brief_from_candidate_visible_pack(client, admin_headers):
    payload = _create_cowork_session(client, admin_headers)

    brief = payload["policy"]["cowork_brief"]
    assert brief["title"].strip()
    assert brief["objective"].strip()
    assert brief["deliverables"] == [
        {"key": "action_plan", "label": "Action plan", "done": False},
        {
            "key": "stakeholder_note",
            "label": "Stakeholder note",
            "done": False,
        },
    ]
    assert brief["project"] == ""
    # D14.1: no reviewer-only material may reach the candidate-facing brief.
    serialized = json.dumps(payload["policy"])
    assert "reviewer/key.json" not in serialized
    for marker in ("known_traps", "instructor_key", "proposal_summary_key", "hidden_ground_truth"):
        assert marker not in serialized


def test_cowork_brief_is_frozen_against_later_authoring_edit(client, admin_headers, candidate_headers):
    payload = _create_cowork_session(client, admin_headers)
    session_id = payload["id"]
    original_brief = payload["policy"]["cowork_brief"]

    # A post-creation authoring edit to the case must not drift the live session's
    # frozen brief snapshot.
    session = session_repository.get_session(session_id)
    case = case_repository.case_for_task_family(session.task_family_id)
    case.title = "Rewritten authoring title after launch"
    case_repository.save_case(case)

    response = client.get(f"/v1/sessions/{session_id}", headers=candidate_headers)
    assert response.status_code == 200
    current_brief = response.json()["policy"]["cowork_brief"]
    assert {
        key: current_brief[key]
        for key in ("project", "title", "objective")
    } == {
        key: original_brief[key]
        for key in ("project", "title", "objective")
    }
    assert [row["label"] for row in current_brief["deliverables"]] == [
        row["label"] for row in original_brief["deliverables"]
    ]
    assert original_brief["title"] != "Rewritten authoring title after launch"


def test_get_session_keeps_static_cowork_deliverable_definitions(
    client,
    admin_headers,
    candidate_headers,
):
    payload = _create_cowork_session(client, admin_headers)
    session_id = payload["id"]
    artifacts = workspace_service.list_artifacts(session_id)
    deliverables = {
        artifact["latest_revision"]["metadata"].get("material_id"): artifact
        for artifact in artifacts
        if artifact["status"] == "active"
    }
    assert {"action_plan", "stakeholder_note"} <= deliverables.keys()

    fresh = client.get(f"/v1/sessions/{session_id}", headers=candidate_headers)

    assert fresh.status_code == 200
    assert fresh.json()["policy"]["cowork_brief"]["deliverables"] == [
        {"key": "action_plan", "label": "Action plan", "done": False},
        {
            "key": "stakeholder_note",
            "label": "Stakeholder note",
            "done": False,
        },
    ]

    action_plan = deliverables["action_plan"]
    changeset = complete_workspace_changeset(
        session_id=session_id,
        summary="Confirm the action owner",
        rationale="Apply the candidate-requested ownership detail.",
        operations=[
            _operation(
                action_plan,
                '{"next_step": "Confirm owner"}',
            )
        ],
    )
    applied = changeset
    assert applied["status"] == "applied"

    response = client.get(f"/v1/sessions/{session_id}", headers=candidate_headers)

    assert response.status_code == 200
    assert response.json()["policy"]["cowork_brief"]["deliverables"] == [
        {"key": "action_plan", "label": "Action plan", "done": False},
        {
            "key": "stakeholder_note",
            "label": "Stakeholder note",
            "done": False,
        },
    ]


def test_workspace_progress_autolinks_and_preserves_selection_after_revision(
    client,
    admin_headers,
    candidate_headers,
):
    payload = _create_cowork_session(client, admin_headers)
    session_id = payload["id"]
    action_plan = next(
        artifact
        for artifact in workspace_service.list_artifacts(session_id)
        if artifact["status"] == "active"
        and artifact["latest_revision"]["metadata"].get("material_id")
        == "action_plan"
    )
    stakeholder_note = next(
        artifact
        for artifact in workspace_service.list_artifacts(session_id)
        if artifact["status"] == "active"
        and artifact["latest_revision"]["metadata"].get("material_id")
        == "stakeholder_note"
    )

    fresh = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        headers=candidate_headers,
    )

    assert fresh.status_code == 200
    assert [
        (row["key"], row["selected_artifact_id"])
        for row in fresh.json()["deliverables"]
    ] == [
        ("action_plan", action_plan["artifact_id"]),
        (
            "stakeholder_note",
            stakeholder_note["artifact_id"],
        ),
    ]

    changeset = complete_workspace_changeset(
        session_id=session_id,
        summary="Confirm the action owner",
        rationale="Apply the candidate-requested ownership detail.",
        operations=[_operation(action_plan, '{"next_step": "Confirm owner"}')],
    )
    applied = changeset
    assert applied["status"] == "applied"
    selected = client.put(
        f"/v1/sessions/{session_id}/workspace/deliverables/action_plan/selection",
        headers=candidate_headers,
        json={"artifact_id": action_plan["artifact_id"]},
    )
    assert selected.status_code == 200, selected.text

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        headers=candidate_headers,
    )

    assert response.status_code == 200
    assert [
        (row["key"], row["selected_artifact_id"])
        for row in response.json()["deliverables"]
    ] == [
        ("action_plan", action_plan["artifact_id"]),
        (
            "stakeholder_note",
            stakeholder_note["artifact_id"],
        ),
    ]


def test_get_session_cowork_brief_does_not_scan_all_artifact_revisions(
    client,
    admin_headers,
    candidate_headers,
    monkeypatch,
):
    payload = _create_cowork_session(client, admin_headers)

    def fail_full_table_scan():
        raise AssertionError("candidate workspace brief must use keyed revision reads")

    monkeypatch.setattr(
        store.candidate_workspace_artifact_revisions,
        "values",
        fail_full_table_scan,
    )

    response = client.get(
        f"/v1/sessions/{payload['id']}",
        headers=candidate_headers,
    )

    assert response.status_code == 200


def test_get_session_cowork_brief_degrades_checklist_when_ancestor_is_missing(
    client,
    admin_headers,
    candidate_headers,
    monkeypatch,
):
    payload = _create_cowork_session(client, admin_headers)
    session_id = payload["id"]
    action_plan = next(
        artifact
        for artifact in workspace_service.list_artifacts(session_id)
        if artifact["latest_revision"]["metadata"].get("material_id")
        == "action_plan"
    )
    missing_revision_id = action_plan["latest_revision_id"]
    workspace_service.append_revision(
        artifact_id=action_plan["artifact_id"],
        base_revision_id=missing_revision_id,
        content='{"next_step": "Confirm owner"}',
        created_by_actor="candidate",
    )
    get_revision = workspace_service.get_revision

    def get_revision_with_missing_ancestor(revision_id: str):
        if revision_id == missing_revision_id:
            raise WorkspaceConflictError("revision_not_found")
        return get_revision(revision_id)

    monkeypatch.setattr(
        workspace_service,
        "get_revision",
        get_revision_with_missing_ancestor,
    )

    response = client.get(
        f"/v1/sessions/{session_id}",
        headers=candidate_headers,
    )

    assert response.status_code == 200
    assert response.json()["policy"]["cowork_brief"]["deliverables"] == [
        {"key": "action_plan", "label": "Action plan", "done": False},
        {
            "key": "stakeholder_note",
            "label": "Stakeholder note",
            "done": False,
        },
    ]


def test_get_session_cowork_brief_degrades_checklist_when_latest_revision_is_missing(
    client,
    admin_headers,
    candidate_headers,
):
    payload = _create_cowork_session(client, admin_headers)
    session_id = payload["id"]
    action_plan = next(
        artifact
        for artifact in workspace_service.list_artifacts(session_id)
        if artifact["latest_revision"]["metadata"].get("material_id")
        == "action_plan"
    )
    stored = store.candidate_workspace_artifacts[action_plan["artifact_id"]]
    store.candidate_workspace_artifacts[action_plan["artifact_id"]] = {
        **stored,
        "latest_revision_id": "revision-missing",
    }

    response = client.get(
        f"/v1/sessions/{session_id}",
        headers=candidate_headers,
    )

    assert response.status_code == 200
    assert response.json()["policy"]["cowork_brief"]["deliverables"] == [
        {"key": "action_plan", "label": "Action plan", "done": False},
        {
            "key": "stakeholder_note",
            "label": "Stakeholder note",
            "done": False,
        },
    ]


@pytest.mark.parametrize('addition', [
    '<script>bad</script>',
    '<style>unused</style>',
    '<li data-id="orphan">Outside</li>',
    '<strong>Outside</strong>',
    '<div><section data-slide="9" data-id="nested"></section></div>',
])
def test_candidate_deck_save_refuses_invalid_and_stores_canonical(client, candidate_headers, addition):
    from pathlib import Path
    from app.content.deck_html_rules import DeckHTMLValidationError
    from app.core.deck_html import canonicalize_deck
    source = (Path(__file__).parents[1] / 'fixtures/deck_v1/sample.html').read_text()
    session_id = _session()
    artifact = workspace_service.create_artifact(
        session_id=session_id, artifact_type='html', title='Deck', content=source,
        created_by_actor='system', metadata={'path': 'deck.html', 'content_mode': 'deck_html_v1'},
    )
    url = f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}/revisions"
    payload = {'base_revision_id': artifact['latest_revision_id'],
               'base_content_hash': artifact['latest_revision']['content_hash'],
               'client_save_id': str(uuid4()), 'content': source.replace('</section>', addition + '</section>', 1)}
    with pytest.raises(DeckHTMLValidationError) as validator_error:
        canonicalize_deck(payload['content'])
    refused = client.post(url, headers=candidate_headers, json=payload)
    assert refused.status_code == 409, refused.text
    assert refused.json()['detail'] == f'deck_html_invalid:{validator_error.value.rule}'
    assert refused.json()['error_code'] == 'deck_html_invalid'
    assert workspace_service.get_artifact(artifact['artifact_id'])['latest_revision_id'] == artifact['latest_revision_id']
    edited = source.replace('Q3 workforce plan', 'Q4 workforce plan').replace('data-id="s1"', "data-id='s1'")
    saved = client.post(url, headers=candidate_headers, json={**payload, 'content': edited})
    assert saved.status_code == 201, saved.text
    assert saved.json()['artifact']['latest_revision']['content'] == canonicalize_deck(edited).decode()


def test_candidate_deck_save_refuses_quote_only_change(client, candidate_headers):
    from pathlib import Path
    session_id = _session()
    artifact = workspace_service.create_artifact(
        session_id=session_id, artifact_type='html', title='Deck',
        content=(Path(__file__).parents[1] / 'fixtures/deck_v1/sample.html').read_text(),
        created_by_actor='system', metadata={'content_mode': 'deck_html_v1'},
    )
    revision = artifact['latest_revision']
    response = client.post(
        f"/v1/sessions/{session_id}/workspace/artifacts/{artifact['artifact_id']}/revisions",
        headers=candidate_headers, json={
            'base_revision_id': revision['revision_id'], 'base_content_hash': revision['content_hash'],
            'client_save_id': str(uuid4()), 'content': revision['content'].replace('data-id="s1"', "data-id='s1'"),
        },
    )
    assert response.status_code == 409, response.text
    assert response.json()['detail'] == 'artifact_content_unchanged'
    assert workspace_service.get_artifact(artifact['artifact_id'])['latest_revision_id'] == revision['revision_id']


@pytest.mark.parametrize('body,prior', [
    ('Read every source file.', None),
    ('Read every source file and briefly describe each one in 1-2 sentences ', None),
    ('Read every source file and briefly describe each one in 1-2 sentences', 'candidate'),
])
def test_starting_suggestion_rejects_unowned_text_or_later_use(client, candidate_headers, body, prior):
    session_id = _session()
    if prior:
        workspace_service.append_message(session_id=session_id, role=prior, body='Earlier message.', created_by_actor=prior)
    before = workspace_service.list_messages(session_id)
    events = session_repository.list_events(session_id)
    response = client.post(f'/v1/sessions/{session_id}/workspace/messages', headers=candidate_headers,
        json={'body': body, 'metadata': {'interaction_type': 'starting_suggestion'}})
    assert response.status_code == 409, response.text
    assert 'candidate_workspace_message_interaction_invalid' in response.text
    assert workspace_service.list_messages(session_id) == before
    assert session_repository.list_events(session_id) == events


@pytest.mark.parametrize('interaction_type', [None, 'question'])
def test_assistant_reply_batch_preserves_message_interaction(interaction_type):
    session_id = _session()
    metadata = {'interaction_type': interaction_type} if interaction_type else {}
    message = store.append_candidate_workspace_assistant_reply(
        session_id=session_id, message_id=str(uuid4()), body='Which count?', metadata=metadata,
        created_at=datetime.now(timezone.utc),
        assistant_evidence_event={'event_type': 'assistant_message', 'payload': {'reply': 'Which count?'}},
        turn_completed_event={'event_type': 'assistant_turn_completed', 'payload': {
            'outcome_kind': 'question', 'assistant_turn_id': str(uuid4()), 'request_message_id': str(uuid4())}},
    )
    events = session_repository.list_events(session_id)
    assert [row['event_type'] for row in events] == [
        'assistant_message', 'workspace_message_appended', 'assistant_turn_completed',
    ]
    payload = events[1]['payload']
    assert payload['message_id'] == message['message_id']
    if interaction_type:
        assert payload['interaction_type'] == interaction_type
    else:
        assert 'interaction_type' not in payload


def test_starting_suggestion_check_and_append_is_atomic(client):
    session_id = _session()

    def send_once(_index):
        try:
            workspace_service.append_message(session_id=session_id, role='candidate', created_by_actor='candidate',
                body='Read every source file and briefly describe each one in 1-2 sentences',
                metadata={'interaction_type': 'starting_suggestion'})
        except WorkspaceConflictError as error:
            return str(error)
        return 'accepted'

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(send_once, range(2)))
    assert sorted(outcomes) == ['accepted', 'candidate_workspace_message_interaction_invalid']
    assert len(workspace_service.list_messages(session_id)) == 1
    assert len([event for event in session_repository.list_events(session_id)
                if event['event_type'] == 'workspace_message_appended']) == 1
