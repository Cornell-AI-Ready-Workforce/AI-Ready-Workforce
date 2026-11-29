import base64
import json
from datetime import datetime, timedelta, timezone
import hashlib
from uuid import NAMESPACE_URL, UUID, uuid5

from app.providers.registry import invalidate_tenant_provider_cache
from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import session_repository
from app.repositories.store import store
from workspace_turn_helpers import (
    _post_message,
    _session,
)


def test_assistant_turn_stages_shell_files_once_and_replays_compact_receipt(
    docker_executor_backend,
    client,
    candidate_headers,
    monkeypatch,
):
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Build a small HTML review draft, but do not apply it yet.",
    )
    generated = b"<h1>Review draft</h1>\n"
    encoded = base64.b64encode(generated).decode("ascii")
    provider_calls = 0

    class FakeExecutor:
        runtime_backend = "docker"
        run_count = 0

        def run_shell(self, _request):
            self.run_count += 1
            return {
                "ok": True,
                "exit_code": 0,
                "stdout": "built\n",
                "stderr": "",
                "stdout_truncated": False,
                "stderr_truncated": False,
                "error": None,
                "runtime_ms": 4,
                "runtime_backend": "docker",
                "generated_files": [
                    {
                        "path": "outputs/review.html",
                        "content_base64": encoded,
                        "sha256": hashlib.sha256(generated).hexdigest(),
                        "size_bytes": len(generated),
                    }
                ],
            }

    executor = FakeExecutor()

    def assistant_completion(**kwargs):
        nonlocal provider_calls
        provider_calls += 1
        if provider_calls == 1:
            return {
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_shell_review",
                                    "type": "function",
                                    "function": {
                                        "name": "shell",
                                        "arguments": json.dumps(
                                            {
                                                "command": (
                                                    "printf '<h1>Review draft</h1>\\n' "
                                                    "> outputs/review.html"
                                                )
                                            }
                                        ),
                                    },
                                }
                            ],
                        }
                    }
                ]
            }
        assert encoded not in json.dumps(kwargs["messages"])
        shell_receipt = json.loads(kwargs["messages"][-1]["content"])
        staged_output_id = shell_receipt["staged_outputs"][0][
            "staged_output_id"
        ]
        return {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_patch_staged_review",
                                "type": "function",
                                "function": {
                                    "name": "patch",
                                    "arguments": json.dumps(
                                        {
                                            "summary": "Add HTML review draft",
                                            "rationale": (
                                                "Present the generated file for candidate approval."
                                            ),
                                            "files": [
                                                {
                                                    "path": "outputs/review.html",
                                                    "staged_output_id": staged_output_id,
                                                    "artifact_type": "html",
                                                    "title": "Review draft",
                                                }
                                            ],
                                        }
                                    ),
                                },
                            }
                        ],
                    }
                }
            ]
        }

    monkeypatch.setattr(
        "app.services.ai_assistant_tools.get_session_executor",
        lambda: executor,
    )
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        assistant_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")

    first = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    replay = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert first.status_code == replay.status_code == 201
    assert first.json()["kind"] == "change_set"
    assert replay.json()["changeset"]["changeset_id"] == first.json()[
        "changeset"
    ]["changeset_id"]
    assert executor.run_count == 1
    assert provider_calls == 2
    # values() is an unordered SELECT; pin the order by step_index.
    rows = sorted(
        store.candidate_workspace_tool_invocations.values(),
        key=lambda row: row["step_index"],
    )
    assert len(rows) == 2
    assert rows[0]["tool_name"] == "shell"
    assert rows[0]["status"] == "completed"
    assert rows[1]["tool_name"] == "patch"
    assert rows[1]["status"] == "completed"
    assert encoded not in json.dumps(rows[0]["result"])
    staged = list(store.candidate_workspace_staged_outputs.values())
    assert len(staged) == 1
    assert staged[0]["metadata"]["path"] == "outputs/review.html"
    applied = first.json()["changeset"]

    assert applied["status"] == "applied"
    artifact = workspace_service.list_artifacts(session_id)[0]
    assert artifact["latest_revision"]["content"] == staged[0]["content"]


def test_stale_pending_shell_invocation_is_refused_when_shell_is_no_longer_offered(
    client,
    candidate_headers,
    monkeypatch,
):
    # Recorded while the docker backend offered shell; resumed after the
    # deployment switched to a backend that does not offer it (the suite
    # default local_subprocess). The stale request must be refused before
    # reaching the executor.
    session_id = _session()
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Build a small HTML review draft.",
    )
    turn_id = str(
        uuid5(
            NAMESPACE_URL,
            f"aiw:candidate-workspace-assistant-turn:{session_id}:{request_message_id}",
        )
    )
    invocation_id = str(
        uuid5(
            NAMESPACE_URL,
            f"aiw:candidate-workspace-assistant-tool:{turn_id}:0",
        )
    )
    stale_at = datetime.now(timezone.utc) - timedelta(minutes=9)
    store.candidate_workspace_tool_invocations[invocation_id] = {
        "invocation_id": invocation_id,
        "tenant_id": "tenant_a",
        "session_id": session_id,
        "assistant_turn_id": turn_id,
        "request_message_id": request_message_id,
        "step_index": 0,
        "provider_tool_call_id": "call_shell_stale",
        "tool_name": "shell",
        "arguments": {"command": "printf 'draft' > outputs/review.html"},
        "status": "requested",
        "result": None,
        "result_sha256": None,
        "error_code": None,
        "created_at": stale_at,
        "updated_at": stale_at,
        "completed_at": None,
    }
    base_payload = {
        "actor_type": "assistant",
        "assistant_turn_id": turn_id,
        "request_message_id": request_message_id,
    }
    session_repository.append_events(
        UUID(session_id),
        [
            {
                "event_type": "assistant_turn_started",
                "payload": {**base_payload, "candidate_id": "candidate_1"},
                "occurred_at": stale_at,
                "producer_event_id": f"assistant-turn-start:{turn_id}",
            },
            {
                "event_type": "assistant_workspace_tool_requested",
                "payload": {
                    **base_payload,
                    "assistant_tool_invocation_id": invocation_id,
                    "provider_tool_call_id": "call_shell_stale",
                    "step_index": 0,
                    "tool_name": "shell",
                },
                "occurred_at": stale_at,
                "producer_event_id": (
                    f"assistant-turn-tool-requested:{turn_id}:0"
                ),
            },
        ],
        producer="assistant",
    )
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("provider must not run for a refused stale turn")
        ),
    )
    invalidate_tenant_provider_cache("tenant_a")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 409
    assert response.json()["error_code"] == "assistant_turn_state_malformed"
