import json

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.model_calls import LLMCallRecordModel
from app.providers.registry import invalidate_tenant_provider_cache
from app.services.ai_assistant_tools import ai_assistant_host
from app.services.candidate_workspace import workspace_service
from app.content.candidate_workspace_identity import canonical_tool_result
from app.repositories.store import store
from workspace_turn_helpers import (
    _artifact,
    _post_message,
    _session,
    _source_pack_session,
)


def test_first_heavy_turn_preloads_full_attempt_source_pack_without_read_round_trips(
    client,
    candidate_headers,
    monkeypatch,
) -> None:
    markers = [f"Immutable pack source marker {index}." for index in range(1, 6)]
    session_id, seeded = _source_pack_session(markers)
    sources = [artifact for artifact in seeded if artifact["status"] == "source"]
    workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="document",
        title="Candidate deliverable",
        content="Workspace-generated deliverable marker must not be preloaded.",
        created_by_actor="candidate",
        metadata={"path": "outputs/candidate-deliverable.md"},
    )
    workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="source_material",
        title="Unbound source",
        content="Non-pack source marker must not be preloaded.",
        created_by_actor="system",
        status="source",
        metadata={"path": "sources/unbound.md"},
    )
    calls: list[dict] = []

    def assistant_completion(**kwargs):
        calls.append(kwargs)
        return {
            "choices": [{"message": {"content": "The source pack is available."}}],
            "usage": {"prompt_tokens": 200, "completion_tokens": 8, "total_tokens": 208},
        }

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        assistant_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Use all five source files to prepare the complete deliverable.",
        attached=[source["artifact_id"] for source in sources],
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 201, response.text
    assert len(calls) == 1
    prompt = calls[0]["messages"][0]["content"]
    assert "Preloaded immutable attempt source pack files" in prompt
    for source, marker in zip(sources, markers, strict=True):
        assert f'"artifact_id": "{source["artifact_id"]}"' in prompt
        assert f'"content": "{marker}"' in prompt
    assert "Workspace-generated deliverable marker must not be preloaded." not in prompt
    assert "Draft stakeholder note." not in prompt
    assert "Non-pack source marker must not be preloaded." not in prompt
    assert not store.candidate_workspace_tool_invocations.values_for_tenant(
        "tenant_a"
    )
    with SessionLocal() as db:
        call_record = db.execute(
            select(LLMCallRecordModel).where(
                LLMCallRecordModel.session_id == session_id
            )
        ).scalar_one()
    assert call_record.prompt_tokens == 200
    assert call_record.request_params["prompt_messages"] == [{"role": "user", "content": prompt}]
    assert calls[0]["messages"] == [{"role": "user", "content": prompt}]


@pytest.mark.parametrize("size", [50_000, 70_000])
def test_preloaded_source_uses_the_read_tool_result_size_cap(
    client,
    candidate_headers,
    monkeypatch,
    size,
) -> None:
    large_content = "x" * size
    session_id, seeded = _source_pack_session([large_content])
    source = next(artifact for artifact in seeded if artifact["status"] == "source")
    expected_read = ai_assistant_host.handle_tool_call(
        session_id=session_id,
        tool_name="read",
        arguments={"artifact_id": source["artifact_id"]},
        attached_source_ids=frozenset({source["artifact_id"]}),
    )
    calls: list[dict] = []

    def assistant_completion(**kwargs):
        calls.append(kwargs)
        return {"choices": [{"message": {"content": "The source is loaded."}}]}

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        assistant_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Summarize the complete source.",
        attached=[source["artifact_id"]],
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )

    assert response.status_code == 201, response.text
    assert len(canonical_tool_result(expected_read).encode("utf-8")) <= 64_000
    if size == 50_000:
        assert expected_read["content"] == large_content
        assert "truncated" not in expected_read
    else:
        assert expected_read["truncated"] is True
        assert expected_read["truncation"]["content_bytes_total"] == size
        assert expected_read["truncation"]["content_bytes_returned"] > 50_000
    prompt = calls[0]["messages"][0]["content"]
    assert json.dumps([expected_read], ensure_ascii=False, sort_keys=True, default=str) in prompt


def test_preloaded_pack_source_is_not_repeated_by_persisted_reads(
    client,
    candidate_headers,
    monkeypatch,
) -> None:
    marker = "Persisted preload deduplication marker 8246."
    session_id, seeded = _source_pack_session([marker])
    source = next(artifact for artifact in seeded if artifact["status"] == "source")
    calls: list[dict] = []

    def assistant_completion(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return {
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_read_preloaded_source",
                                    "type": "function",
                                    "function": {
                                        "name": "read",
                                        "arguments": json.dumps(
                                            {"artifact_id": source["artifact_id"]}
                                        ),
                                    },
                                }
                            ],
                        }
                    }
                ]
            }
        text = "Source read complete." if len(calls) == 2 else "Source reused."
        return {"choices": [{"message": {"content": text}}]}

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        assistant_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")
    first_request_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Read the source.",
        attached=[source["artifact_id"]],
    )
    first = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": first_request_id},
    )
    assert first.status_code == 201, first.text

    second_request_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Reuse the same source.",
    )
    second = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": second_request_id},
    )

    assert second.status_code == 201, second.text
    second_prompt = calls[2]["messages"][0]["content"]
    assert second_prompt.count(marker) == 1
    assert "Carried current file reads:" not in second_prompt


def test_second_turn_includes_unchanged_file_read_from_first_turn(
    client,
    candidate_headers,
    monkeypatch,
) -> None:
    session_id = _session()
    content = "x" * 49_999 + "!"
    source = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="source_material",
        title="Carry forward.md",
        content=content,
        created_by_actor="system",
        status="source",
        metadata={"path": "sources/carry-forward.md"},
    )
    calls: list[dict] = []

    def assistant_completion(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return {
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_read_carry_forward",
                                    "type": "function",
                                    "function": {
                                        "name": "read",
                                        "arguments": json.dumps(
                                            {"artifact_id": source["artifact_id"]}
                                        ),
                                    },
                                }
                            ],
                        }
                    }
                ]
            }
        response_text = (
            "I read the source."
            if len(calls) == 2
            else "The carried source contains marker 4821."
        )
        return {"choices": [{"message": {"content": response_text}}]}

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        assistant_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")

    first_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Read the carry-forward source.",
        attached=[source["artifact_id"]],
    )
    first = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": first_message_id},
    )
    assert first.status_code == 201, first.text

    second_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "What marker was in that source?",
    )
    second = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": second_message_id},
    )

    assert second.status_code == 201, second.text
    assert len(calls) == 3
    second_turn_prompt = calls[2]["messages"][0]["content"]
    assert "Carried current file reads:" in second_turn_prompt
    assert content in second_turn_prompt
    read_rows = [
        row
        for row in store.candidate_workspace_tool_invocations.values()
        if row["tool_name"] == "read"
    ]
    assert len(read_rows) == 1
    assert read_rows[0]["result"]["content"] == content


def test_source_preload_retains_two_later_read_pages(client, candidate_headers, monkeypatch):
    markers = [f"Source page {index} marker 8317." for index in range(3)]
    pages = [marker + "\n" + "source row\n" * 4_000 for marker in markers]
    session_id, seeded = _source_pack_session(["".join(pages)])
    source = next(artifact for artifact in seeded if artifact["status"] == "source")
    offsets = [len("".join(pages[:index]).encode()) for index in range(1, 3)]
    calls = []

    def completion(**kwargs):
        calls.append(kwargs)
        if len(calls) <= 2:
            return {"choices": [{"message": {"tool_calls": [{
                "id": f"later_page_{len(calls)}", "type": "function",
                "function": {"name": "read", "arguments": json.dumps({
                    "artifact_id": source["artifact_id"], "offset": offsets[len(calls) - 1],
                })},
            }]}}]}
        return {"choices": [{"message": {"content": "Done."}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")
    endpoint = f"/v1/sessions/{session_id}/workspace/assistant/turn"
    first_id = _post_message(client, candidate_headers, session_id, "Read all pages.",
                             attached=[source["artifact_id"]])
    first = client.post(endpoint, headers=candidate_headers, json={"request_message_id": first_id})
    assert first.status_code == 201, first.text
    next_id = _post_message(client, candidate_headers, session_id, "Use the source again.")
    second = client.post(endpoint, headers=candidate_headers, json={"request_message_id": next_id})
    assert second.status_code == 201, second.text
    prompt = calls[3]["messages"][0]["content"]
    assert all(marker in prompt for marker in markers)
    assert prompt.count(markers[0]) == 1

    # A source omitted by the attachment resolver must not regain access through carried pages.
    monkeypatch.setattr("app.services.candidate_workspace_turn.loop.attached_source_ids", lambda *_: frozenset())
    last_id = _post_message(client, candidate_headers, session_id, "Continue.")
    last = client.post(endpoint, headers=candidate_headers, json={"request_message_id": last_id})
    assert last.status_code == 201, last.text
    assert all(marker not in calls[4]["messages"][0]["content"] for marker in markers)


def test_non_source_carries_only_its_latest_read_page(client, candidate_headers, monkeypatch):
    markers = [f"Output page {index} marker 6124." for index in range(3)]
    pages = [marker + "\n" + "output row\n" * 4_000 for marker in markers]
    session_id = _session()
    artifact = _artifact(session_id)
    artifact = workspace_service.append_revision(artifact_id=artifact["artifact_id"],
        base_revision_id=artifact["latest_revision_id"], content="".join(pages), created_by_actor="candidate")
    offsets = [len("".join(pages[:index]).encode()) for index in range(3)]
    calls = []

    def completion(**kwargs):
        calls.append(kwargs)
        if len(calls) <= 3:
            return {"choices": [{"message": {"tool_calls": [{
                "id": f"output_page_{len(calls)}", "type": "function", "function": {
                    "name": "read", "arguments": json.dumps({"artifact_id": artifact["artifact_id"],
                                                              "offset": offsets[len(calls) - 1]}),
                },
            }]}}]}
        return {"choices": [{"message": {"content": "Done."}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")
    endpoint = f"/v1/sessions/{session_id}/workspace/assistant/turn"
    first_id = _post_message(client, candidate_headers, session_id, "Read all output pages.")
    first = client.post(endpoint, headers=candidate_headers, json={"request_message_id": first_id})
    assert first.status_code == 201, first.text
    next_id = _post_message(client, candidate_headers, session_id, "Continue with the output.")
    second = client.post(endpoint, headers=candidate_headers, json={"request_message_id": next_id})
    assert second.status_code == 201, second.text
    prompt = calls[4]["messages"][0]["content"]
    assert markers[-1] in prompt
    assert all(marker not in prompt for marker in markers[:-1])


def test_second_turn_discards_carried_read_after_artifact_revision_changes(
    client,
    candidate_headers,
    monkeypatch,
) -> None:
    session_id = _session()
    artifact = _artifact(session_id)
    old_content = "Stale revision marker 7319."
    artifact = workspace_service.append_revision(
        artifact_id=artifact["artifact_id"],
        base_revision_id=artifact["latest_revision_id"],
        content=old_content,
        created_by_actor="candidate",
    )
    calls: list[dict] = []

    def assistant_completion(**kwargs):
        calls.append(kwargs)
        if len(calls) in {1, 3}:
            return {
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": f"call_read_revision_{len(calls)}",
                                    "type": "function",
                                    "function": {
                                        "name": "read",
                                        "arguments": json.dumps(
                                            {"artifact_id": artifact["artifact_id"]}
                                        ),
                                    },
                                }
                            ],
                        }
                    }
                ]
            }
        return {"choices": [{"message": {"content": "Read complete."}}]}

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        assistant_completion,
    )
    invalidate_tenant_provider_cache("tenant_a")
    first_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Read the current kickoff email.",
    )
    first = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": first_message_id},
    )
    assert first.status_code == 201, first.text

    current = workspace_service.get_artifact(artifact["artifact_id"])
    updated = workspace_service.append_revision(
        artifact_id=artifact["artifact_id"],
        base_revision_id=current["latest_revision_id"],
        content="Current revision marker 8452.",
        created_by_actor="candidate",
    )
    second_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Read the kickoff email again.",
    )
    second = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": second_message_id},
    )

    assert second.status_code == 201, second.text
    assert len(calls) == 4
    second_turn_prompt = calls[2]["messages"][0]["content"]
    assert old_content not in second_turn_prompt
    assert updated["latest_revision_id"] in second_turn_prompt
    fresh_tool_result = calls[3]["messages"][-1]
    assert fresh_tool_result["role"] == "tool"
    assert "Current revision marker 8452." in fresh_tool_result["content"]
    read_rows = [
        row
        for row in store.candidate_workspace_tool_invocations.values()
        if row["tool_name"] == "read"
    ]
    assert len(read_rows) == 2
