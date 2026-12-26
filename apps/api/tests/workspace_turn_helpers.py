import json
from datetime import datetime
from uuid import NAMESPACE_URL, UUID, uuid5

from helpers import create_candidate_workspace_family, create_frozen_session

from app.core.config import get_settings
from app.providers.registry import invalidate_tenant_provider_cache
from app.schemas.sessions import Session
from app.schemas.source_packs import SourcePackMaterial
from app.services.candidate_workspace import workspace_service
from app.services.instrument_snapshot import build_instrument_snapshot
from app.repositories.runtime import session_repository, source_pack_repository
from app.services.source_pack_workspace import (
    frozen_instrument_workspace_seed_plan,
    seed_generated_source_pack_workspace,
)


def _session(
    *,
    candidate_id: str = "candidate_1",
    assistant_mode: str = "assessment_ai_assisted",
    assessment_mode: str | None = None,
    raw_content_opt_in: bool = True,
) -> str:
    policy = {
        "raw_content_opt_in": raw_content_opt_in,
        "assistant_mode": assistant_mode,
        "workspace_runtime": "candidate_workspace",
    }
    if assessment_mode is not None:
        policy["assessment_mode"] = assessment_mode
    session = create_frozen_session(
        candidate_id=candidate_id,
        policy=policy,
        status="active",
    )
    return str(session.id)


def _source_pack_session(
    contents: list[str],
    *,
    plan_and_email: bool = False,
) -> tuple[str, list[dict]]:
    family = create_candidate_workspace_family()
    pack_id = family.flow_config.attempts[0].source_pack_id
    assert pack_id is not None
    pack = source_pack_repository.get_pack(pack_id)
    assert pack is not None
    materials: list[SourcePackMaterial] = []
    for index, content in enumerate(contents, start=1):
        material_id = f"latency-source-{index}"
        path = f"sources/latency-source-{index}.md"
        materials.append(
            SourcePackMaterial(
                id=material_id,
                title=path,
                content=content,
                metadata={
                    "candidate_visible": True,
                    "path": path,
                    "artifact_type": "md",
                },
            )
        )
    pack = pack.model_copy(update={"materials": [*materials, *pack.materials[1:]]})
    if plan_and_email:
        names = {'action_plan': ('working_session_plan', 'Working session plan'),
                 'stakeholder_note': ('update_to_supervisor', 'Update to supervisor')}
        pack = pack.model_copy(update={'materials': [
            material.model_copy(update={'metadata': {**material.metadata,
                'deliverable': names[material.metadata['deliverable']][0],
                'deliverable_label': names[material.metadata['deliverable']][1]}})
            if material.metadata.get('deliverable') in names else material for material in pack.materials
        ]})
        family = family.model_copy(update={'variants': [variant.model_copy(update={
            'deliverables': ['working_session_plan', 'update_to_supervisor']}) for variant in family.variants]})
    source_pack_repository.save_pack(pack)
    policy = {
        "raw_content_opt_in": True,
        "assistant_mode": "assessment_ai_assisted",
        "workspace_runtime": "candidate_workspace",
    }
    instrument_snapshot = build_instrument_snapshot(
        family,
        tenant_id="tenant_a",
        session_policy=policy,
    )
    session = Session(
        tenant_id="tenant_a",
        task_family_id=family.id,
        candidate_id="candidate_1",
        status="active",
        policy=policy,
        instrument_snapshot=instrument_snapshot,
        simulation_spec_id=str(instrument_snapshot["simulation_spec"]["id"]),
        simulation_spec_version=str(
            instrument_snapshot["simulation_spec"]["version"]
        ),
    )
    session_repository.save_session(session)
    plan = frozen_instrument_workspace_seed_plan(
        instrument_snapshot,
        tenant_id="tenant_a",
    )
    session_id = str(session.id)
    return session_id, seed_generated_source_pack_workspace(session_id, plan)


def _post_message(
    client,
    candidate_headers: dict[str, str],
    session_id: str,
    body: str,
    attached: list[str] | None = None,
    metadata: dict | None = None,
) -> str:
    response = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=candidate_headers,
        json={"body": body, "attached_artifact_ids": attached or [], "metadata": metadata or {}},
    )
    assert response.status_code == 201
    return response.json()["message_id"]


def _record_assistant_turn(
    *,
    session_id: str,
    request_message_id: str,
    turn_id: str,
    terminal_event_type: str | None,
    candidate_id: str = "candidate_1",
    occurred_at: datetime | None = None,
) -> None:
    payload = {
        "actor_type": "ai_assistant",
        "assistant_turn_id": turn_id,
        "request_message_id": request_message_id,
    }
    started_event = {
        "event_type": "assistant_turn_started",
        "payload": {**payload, "candidate_id": candidate_id},
    }
    if occurred_at is not None:
        started_event["occurred_at"] = occurred_at
    events = [started_event]
    if terminal_event_type is not None:
        terminal_payload = dict(payload)
        if terminal_event_type == "assistant_turn_failed":
            terminal_payload["error_code"] = "assistant_turn_provider_unavailable"
        else:
            terminal_payload.update(
                {
                    "outcome_kind": "assistant_message",
                    "assistant_message_id": "unused-in-retry-validation",
                }
            )
        events.append(
            {
                "event_type": terminal_event_type,
                "payload": terminal_payload,
            }
        )
    session_repository.append_events(
        UUID(session_id),
        events,
        producer="assistant",
    )


def _retry_turn_id(
    session_id: str,
    request_message_id: str,
    retry_of_assistant_turn_id: str,
) -> str:
    return str(
        uuid5(
            NAMESPACE_URL,
            "aiw:candidate-workspace-assistant-turn-retry:"
            f"{session_id}:{request_message_id}:{retry_of_assistant_turn_id}",
        )
    )


def _inject_cancel_marker(
    session_id,
    turn_id,
    request_message_id,
    *,
    stage,
    retry_of_assistant_turn_id=None,
):
    payload = {
        "assistant_turn_id": turn_id,
        "request_message_id": request_message_id,
        "cancelled_at": "2026-09-02T00:00:00+00:00",
        "stage": stage,
    }
    if retry_of_assistant_turn_id is not None:
        payload["retry_of_assistant_turn_id"] = retry_of_assistant_turn_id
    session_repository.append_events(
        UUID(session_id),
        [
            {
                "event_type": "assistant_turn_cancelled",
                "producer_event_id": f"assistant-turn-cancelled:{turn_id}",
                "payload": payload,
            }
        ],
        producer="assistant",
    )


def _artifact(session_id: str, *, path: str = "outputs/kickoff_email.md") -> dict:
    return workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="report",
        title="Kickoff email",
        content="Before",
        created_by_actor="candidate",
        metadata={"path": path},
    )


def _operation(artifact: dict, content: str) -> dict:
    return {
        "operation_type": "update_artifact",
        "target_artifact_id": artifact["artifact_id"],
        "target_artifact_type": artifact["artifact_type"],
        "base_revision_id": artifact["latest_revision_id"],
        "operation_payload": {"content": content},
        "before_preview": str(artifact["latest_revision"]["content"]),
        "after_preview": content,
        "summary": "Add a concise closing sentence",
    }


def _patch_arguments(
    artifact: dict,
    content: str,
    *,
    summary: str,
    rationale: str,
) -> dict:
    return {
        "summary": summary,
        "rationale": rationale,
        "files": [
            {
                "path": "outputs/kickoff_email.md",
                "base_revision_id": artifact["latest_revision_id"],
                "hunks": [
                    {
                        "old_text": str(artifact["latest_revision"]["content"]),
                        "new_text": content,
                    }
                ],
            }
        ],
        "supersede_pending": True,
    }


def _write_arguments(
    artifact: dict,
    content: str,
    *,
    summary: str,
    rationale: str,
) -> dict:
    return {
        "summary": summary,
        "rationale": rationale,
        "files": [
            {
                "path": "outputs/kickoff_email.md",
                "content": content,
                "base_revision_id": artifact["latest_revision_id"],
                "artifact_type": artifact["artifact_type"],
            }
        ],
        "supersede_pending": True,
    }


def _read_then_change(artifact, tool, arguments, provider_text=None):
    steps = iter([("read", {"artifact_id": artifact["artifact_id"]}, None), (tool, arguments, provider_text)])

    def complete(**_kwargs):
        name, args, content = next(steps)
        return {"choices": [{"message": {"content": content, "tool_calls": [{
            "id": f"call_{name}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)},
        }]}}]}

    return complete


def _run_mocked_write_turn(
    client,
    candidate_headers,
    monkeypatch,
    *,
    provider_text,
    argument_note=None,
    include_argument_note=False,
    raw_content_opt_in=False,
    session_id=None,
):
    session_id = session_id or _session(raw_content_opt_in=raw_content_opt_in)
    artifact = _artifact(session_id)
    request_message_id = _post_message(
        client,
        candidate_headers,
        session_id,
        "Revise the kickoff email.",
    )
    arguments = _write_arguments(
        artifact,
        "After",
        summary="Revise kickoff email",
        rationale="Candidate requested the edit.",
    )
    if include_argument_note:
        arguments["note"] = argument_note
    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        _read_then_change(artifact, "write", arguments, provider_text),
    )
    monkeypatch.setattr(
        get_settings(),
        "model_assistant",
        "gemini/gemini-3.7-flash",
    )
    invalidate_tenant_provider_cache("tenant_a")
    response = client.post(
        f"/v1/sessions/{session_id}/workspace/assistant/turn",
        headers=candidate_headers,
        json={"request_message_id": request_message_id},
    )
    conversation = client.get(
        f"/v1/sessions/{session_id}/workspace/conversation",
        headers=candidate_headers,
    )
    return session_id, arguments, response, conversation


class WorkerCrash(BaseException):
    """Ends a turn where no handler can record its failure, as a killed process does."""


def forget_leases():
    """Age the lease of a crash that one test process simulates; it would still be fresh."""
    from app.services.candidate_workspace_turn import turn_lease

    turn_lease._lease_store.cache_clear()
