from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from threading import Barrier
from uuid import uuid4

import pytest

from tests_tenancy_postgres.staff_identity import provisioned_access_token
from app.schemas.intake import BusinessContextPack
from app.services.generator_conversation import validate_pack_field_provenance
from app.services.org_directory import ensure_organization


def _headers(*, role: str, tenant_id: str, user_id: str) -> dict[str, str]:
    token = provisioned_access_token(
        role=role,
        tenant_id=tenant_id,
        user_id=user_id,
    ).access_token
    return {"Authorization": f"Bearer {token}"}


def _create_conversation(client, headers: dict[str, str]) -> dict:
    response = client.post(
        "/v1/generator-conversations",
        headers=headers,
        json={},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _append_turn(
    client,
    headers: dict[str, str],
    conversation_id: str,
    *,
    idempotency_key: str,
    payload: dict,
) -> dict:
    response = client.post(
        f"/v1/generator-conversations/{conversation_id}/turns",
        headers={**headers, "Idempotency-Key": idempotency_key},
        json=payload,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_required_slots_summarize_and_missing_slots_use_ratified_copy(
    client,
    admin_headers,
) -> None:
    conversation = _create_conversation(client, admin_headers)
    conversation_id = conversation["id"]

    both_missing = client.post(
        f"/v1/generator-conversations/{conversation_id}/summarize",
        headers=admin_headers,
        json={},
    )
    assert both_missing.status_code == 409
    assert both_missing.json()["detail"] == (
        "Cannot summarize: role focus and core task not answered. Answer role focus and core task, then summarize."
    )

    _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="role-focus-free-text",
        payload={
            "slot_key": "role_focus",
            "content": "Queue intake and escalation",
        },
    )
    core_task_missing = client.post(
        f"/v1/generator-conversations/{conversation_id}/summarize",
        headers=admin_headers,
        json={},
    )
    assert core_task_missing.status_code == 409
    assert core_task_missing.json()["detail"] == (
        "Cannot summarize: core task not answered. Answer core task, then summarize."
    )

    core_task_turn = _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="core-task-free-text",
        payload={
            "slot_key": "core_task_description",
            "content": "Decide which queue owns each incoming request.",
        },
    )
    summarized = client.post(
        f"/v1/generator-conversations/{conversation_id}/summarize",
        headers=admin_headers,
        json={},
    )

    assert summarized.status_code == 201, summarized.text
    pack = summarized.json()
    assert pack["role_focus"] == "Queue intake and escalation"
    assert pack["core_task_description"] == "Decide which queue owns each incoming request."
    assert pack["job_description"] == pack["core_task_description"]
    assert pack["field_provenance"]["job_description"] == {
        "source": "derived_from_slot",
        "conversation_id": conversation_id,
        "turn_id": core_task_turn["turns"][-1]["id"],
        "source_path": "core_task_description",
        "excerpt": pack["job_description"],
        "recorded_at": core_task_turn["turns"][-1]["created_at"],
    }

    refreshed = client.get(
        f"/v1/generator-conversations/{conversation_id}",
        headers=admin_headers,
    )
    assert refreshed.status_code == 200
    assert refreshed.json()["status"] == "summarized"
    assert refreshed.json()["business_context_pack_id"] == pack["id"]


def test_provenance_defaults_and_silent_paste_capture_are_lossless(
    client,
    admin_headers,
) -> None:
    conversation = _create_conversation(client, admin_headers)
    conversation_id = conversation["id"]
    typed_context = "Customer support lead\nfor the west region"
    pasted_raw_text = "  Résumé queue\tline 1\r\nline 2 🔒  "

    with_paste = _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="role-description-with-paste",
        payload={
            "content": typed_context,
            "pasted_documents": [{"raw_text": pasted_raw_text}],
        },
    )
    captured_turn = with_paste["turns"][-1]
    assert captured_turn["content"] == typed_context
    assert captured_turn["pasted_documents"] == [
        {
            "id": captured_turn["pasted_documents"][0]["id"],
            "raw_text": pasted_raw_text,
            "provenance": {
                "source": "pasted_document",
                "conversation_id": conversation_id,
                "turn_id": captured_turn["id"],
                "recorded_at": captured_turn["pasted_documents"][0]["provenance"]["recorded_at"],
            },
        }
    ]

    role_default = _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="role-focus-default",
        payload={
            "slot_key": "role_focus",
            "use_default": True,
        },
    )
    assert role_default["slots"]["role_focus"]["value"] == ("Request triage and support")
    assert role_default["slots"]["role_focus"]["provenance"]["source"] == ("default_applied")
    assert role_default["slots"]["role_focus"]["provenance"]["option_id"] == ("request_triage_and_support")

    core_default = _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="core-task-default",
        payload={
            "slot_key": "core_task_description",
            "use_default": True,
        },
    )
    summarized = client.post(
        f"/v1/generator-conversations/{conversation_id}/summarize",
        headers=admin_headers,
        json={},
    )

    assert summarized.status_code == 201, summarized.text
    pack = summarized.json()
    assert pack["job_description"] == pack["core_task_description"]
    assert pack["role_context"] == {}
    assert pack["materials_hints"] == []
    assert pack["examples"] == []
    assert pack["constraints"] == {}
    assert set(pack["field_provenance"]) == {
        "role_focus",
        "core_task_description",
        "job_description",
    }
    assert pack["field_provenance"]["role_focus"]["source"] == "default_applied"
    assert pack["field_provenance"]["core_task_description"]["source"] == ("default_applied")
    assert pack["field_provenance"]["job_description"] == {
        "source": "derived_from_slot",
        "conversation_id": conversation_id,
        "turn_id": core_default["turns"][-1]["id"],
        "source_path": "core_task_description",
        "excerpt": pack["job_description"],
        "recorded_at": core_default["turns"][-1]["created_at"],
    }
    assert typed_context not in pack["job_description"]
    assert pasted_raw_text not in json.dumps(pack, ensure_ascii=False)


def test_defaulted_slots_derive_job_description_with_honest_provenance(
    client,
    admin_headers,
) -> None:
    conversation = _create_conversation(client, admin_headers)
    conversation_id = conversation["id"]
    _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="defaulted-role",
        payload={"slot_key": "role_focus", "use_default": True},
    )
    core_default = _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="defaulted-core-task",
        payload={"slot_key": "core_task_description", "use_default": True},
    )

    summarized = client.post(
        f"/v1/generator-conversations/{conversation_id}/summarize",
        headers=admin_headers,
        json={},
    )

    assert summarized.status_code == 201, summarized.text
    pack = summarized.json()
    assert pack["job_description"] == (
        "Decide where each incoming request goes and what has to be confirmed before it moves."
    )
    assert pack["field_provenance"]["job_description"] == {
        "source": "derived_from_slot",
        "conversation_id": conversation_id,
        "turn_id": core_default["turns"][-1]["id"],
        "source_path": "core_task_description",
        "excerpt": pack["job_description"],
        "recorded_at": core_default["turns"][-1]["created_at"],
    }


def test_summarize_records_business_context_pack_create_audit(
    client,
    admin_headers,
) -> None:
    conversation = _create_conversation(client, admin_headers)
    conversation_id = conversation["id"]
    _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="audit-role",
        payload={"slot_key": "role_focus", "use_default": True},
    )
    _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="audit-core-task",
        payload={"slot_key": "core_task_description", "use_default": True},
    )

    summarized = client.post(
        f"/v1/generator-conversations/{conversation_id}/summarize",
        headers=admin_headers,
        json={},
    )
    assert summarized.status_code == 201, summarized.text

    summarized_replay = client.post(
        f"/v1/generator-conversations/{conversation_id}/summarize",
        headers=admin_headers,
        json={},
    )
    assert summarized_replay.status_code == 201, summarized_replay.text
    assert summarized_replay.json()["id"] == summarized.json()["id"]

    audit_response = client.get(
        "/v1/audit-logs?action=create&resource_type=business_context_pack",
        headers=admin_headers,
    )
    assert audit_response.status_code == 200
    assert [
        (
            item["action"],
            item["resource_type"],
            item["resource_id"],
            item["actor_role"],
        )
        for item in audit_response.json()["items"]
    ] == [
        (
            "create",
            "business_context_pack",
            summarized.json()["id"],
            "admin",
        )
    ]


def test_transient_summarize_audit_failure_is_recoverable_without_duplicate_audit(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    from app.repositories.audit import audit as write_audit

    conversation = _create_conversation(client, admin_headers)
    conversation_id = conversation["id"]
    _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="transient-audit-role",
        payload={"slot_key": "role_focus", "use_default": True},
    )
    _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="transient-audit-core-task",
        payload={"slot_key": "core_task_description", "use_default": True},
    )

    audit_attempts = 0

    def fail_once(*args, **kwargs):
        nonlocal audit_attempts
        audit_attempts += 1
        if audit_attempts == 1:
            raise RuntimeError("audit backend unavailable")
        return write_audit(*args, **kwargs)

    monkeypatch.setattr("app.services.generator_conversation.audit", fail_once)

    with pytest.raises(RuntimeError, match="audit backend unavailable"):
        client.post(
            f"/v1/generator-conversations/{conversation_id}/summarize",
            headers=admin_headers,
            json={},
        )

    summarized = client.post(
        f"/v1/generator-conversations/{conversation_id}/summarize",
        headers=admin_headers,
        json={},
    )
    assert summarized.status_code == 201, summarized.text

    audit_response = client.get(
        "/v1/audit-logs?action=create&resource_type=business_context_pack",
        headers=admin_headers,
    )
    assert audit_response.status_code == 200
    assert [
        (
            item["action"],
            item["resource_type"],
            item["resource_id"],
            item["actor_role"],
        )
        for item in audit_response.json()["items"]
    ] == [
        (
            "create",
            "business_context_pack",
            summarized.json()["id"],
            "admin",
        )
    ]


def test_provenance_enabled_pack_requires_every_enumerated_item_and_key_path() -> None:
    conversation_id = uuid4()
    turn_id = uuid4()
    recorded_at = datetime.now(timezone.utc)

    def provenance(excerpt: str) -> dict:
        return {
            "source": "operator_edit",
            "conversation_id": conversation_id,
            "turn_id": turn_id,
            "excerpt": excerpt,
            "recorded_at": recorded_at,
        }

    pack_payload = {
        "tenant_id": "tenant_a",
        "name": "Support operations",
        "role_focus": "Request triage and support",
        "role_context": {
            "department": "Customer operations",
            "region": "West",
        },
        "job_description": "Route and resolve support requests.",
        "core_task_description": "Decide where each incoming request goes.",
        "materials_hints": [
            {
                "name": "queue.csv",
                "hint": "A queue snapshot.",
            },
            {
                "name": "policy.md",
                "hint": "The routing policy.",
            },
        ],
        "examples": ["Escalate contradictory ownership."],
        "constraints": {
            "timebox_minutes": 30,
            "synthetic_only": True,
        },
        "field_provenance": {
            "role_focus": provenance("Request triage and support"),
            "core_task_description": provenance("Decide where each incoming request goes."),
            "job_description": provenance("Route and resolve support requests."),
            "role_context.department": provenance("Customer operations"),
            "role_context.region": provenance("West"),
            "materials_hints[0]": provenance("queue.csv"),
            "examples[0]": provenance("Escalate contradictory ownership."),
            "constraints.timebox_minutes": provenance("30"),
            "constraints.synthetic_only": provenance("true"),
        },
    }

    incomplete_pack = BusinessContextPack.model_validate(pack_payload)
    with pytest.raises(ValueError, match="field_provenance"):
        validate_pack_field_provenance(incomplete_pack)

    pack_payload["field_provenance"]["materials_hints[1]"] = provenance("policy.md")
    pack = BusinessContextPack.model_validate(pack_payload)
    validate_pack_field_provenance(pack)

    assert set(pack.field_provenance) == {
        "role_focus",
        "core_task_description",
        "job_description",
        "role_context.department",
        "role_context.region",
        "materials_hints[0]",
        "materials_hints[1]",
        "examples[0]",
        "constraints.timebox_minutes",
        "constraints.synthetic_only",
    }


def test_next_question_tracks_only_the_two_required_slots(
    client,
    admin_headers,
) -> None:
    conversation = _create_conversation(client, admin_headers)
    conversation_id = conversation["id"]
    assert conversation["next_question"]["slot_key"] == "role_focus"

    ordinary_turn = _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="ordinary-context",
        payload={"content": "Operations coordinator"},
    )
    assert ordinary_turn["next_question"]["slot_key"] == "role_focus"

    role_answered = _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="role-focus",
        payload={
            "slot_key": "role_focus",
            "option_id": "intake_and_routing",
        },
    )
    assert role_answered["next_question"]["slot_key"] == ("core_task_description")

    optional_context = _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="optional-context",
        payload={"content": "No additional context is required."},
    )
    assert optional_context["next_question"]["slot_key"] == ("core_task_description")

    complete = _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="core-task",
        payload={
            "slot_key": "core_task_description",
            "option_id": "route_incoming_requests",
        },
    )
    assert complete["next_question"] is None
    assert complete["slots"]["role_focus"]["status"] == "confirmed"
    assert complete["slots"]["core_task_description"]["status"] == "confirmed"


def test_next_questions_expose_only_the_ratified_options_first_copy(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    def _model_call_is_forbidden(**_kwargs):
        raise AssertionError("intake must not call a model")

    monkeypatch.setattr(
        "app.providers.litellm_provider._default_completion_fn",
        _model_call_is_forbidden,
    )
    conversation = _create_conversation(client, admin_headers)
    conversation_id = conversation["id"]
    role_question = conversation["next_question"]
    assert role_question == {
        "slot_key": "role_focus",
        "question_id": "role_focus",
        "prompt": "What kind of work is this role?",
        "options": [
            {
                "option_id": "intake_and_routing",
                "label": "Intake and routing",
                "value": "Intake and routing",
            },
            {
                "option_id": "records_and_data_quality",
                "label": "Records and data quality",
                "value": "Records and data quality",
            },
            {
                "option_id": "request_triage_and_support",
                "label": "Request triage and support",
                "value": "Request triage and support",
            },
            {
                "option_id": "external_research_and_shortlisting",
                "label": "External research and shortlisting",
                "value": "External research and shortlisting",
            },
            {
                "option_id": "matching_and_recommendation",
                "label": "Matching and recommendation",
                "value": "Matching and recommendation",
            },
            {
                "option_id": "outreach_and_communications",
                "label": "Outreach and communications",
                "value": "Outreach and communications",
            },
        ],
        "allow_free_text": True,
        "free_text_label": "Something else",
        "free_text_placeholder": "Describe it in a sentence.",
        "default_option_id": "request_triage_and_support",
        "default_label": "Decide for me",
    }

    after_role = _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="role-default-for-copy",
        payload={"slot_key": "role_focus", "use_default": True},
    )
    core_question = after_role["next_question"]
    assert core_question == {
        "slot_key": "core_task_description",
        "question_id": "core_task_description",
        "prompt": "What does this person decide in their core task?",
        "options": [
            {
                "option_id": "route_incoming_requests",
                "label": "Route incoming requests",
                "value": ("Decide where each incoming request goes and what has to be confirmed before it moves."),
            },
            {
                "option_id": "verify_intake_facts",
                "label": "Verify intake facts",
                "value": (
                    "Decide whether a submitted intake is complete enough to "
                    "move forward, and name what is missing or contradictory."
                ),
            },
            {
                "option_id": "reconcile_conflicting_records",
                "label": "Reconcile conflicting records",
                "value": ("Decide which source records are trustworthy enough to use and which need confirmation."),
            },
            {
                "option_id": "shortlist_from_sources",
                "label": "Shortlist from sources",
                "value": (
                    "Decide which few candidates from the source set should "
                    "advance, and what evidence qualifies each one."
                ),
            },
            {
                "option_id": "draft_outbound_message",
                "label": "Draft an outbound message",
                "value": (
                    "Decide who should be contacted and prepare the message, "
                    "keeping every claim supported by the sources."
                ),
            },
            {
                "option_id": "sequence_the_work",
                "label": "Sequence the work",
                "value": ("Decide what has to happen first, then hand off the rest with the open questions named."),
            },
        ],
        "allow_free_text": True,
        "free_text_label": "Something else",
        "free_text_placeholder": "Describe it in a sentence.",
        "default_option_id": "route_incoming_requests",
        "default_label": "Decide for me",
    }
    for question in (role_question, core_question):
        assert len(question["options"]) >= 2
        assert question["allow_free_text"] is True
        assert question["default_option_id"]
        assert question["default_label"] == "Decide for me"
        assert all(
            option["label"] != option["option_id"] and "_" not in option["label"] for option in question["options"]
        )


def test_turn_idempotency_replays_and_conflicts_without_appending(
    client,
    admin_headers,
) -> None:
    conversation = _create_conversation(client, admin_headers)
    conversation_id = conversation["id"]
    payload = {
        "slot_key": "role_focus",
        "content": "Incident triage and support",
    }

    first = _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="turn-replay",
        payload=payload,
    )
    replay = _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="turn-replay",
        payload=payload,
    )
    assert replay["turns"][-1]["id"] == first["turns"][-1]["id"]
    assert len(replay["turns"]) == 1

    conflict = client.post(
        f"/v1/generator-conversations/{conversation_id}/turns",
        headers={**admin_headers, "Idempotency-Key": "turn-replay"},
        json={
            "slot_key": "role_focus",
            "content": "A different request body",
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == ("Idempotency key was already used for a different conversation or request.")

    refreshed = client.get(
        f"/v1/generator-conversations/{conversation_id}",
        headers=admin_headers,
    )
    assert refreshed.status_code == 200
    assert len(refreshed.json()["turns"]) == 1


def test_turn_idempotency_key_cannot_replay_across_conversations(
    client,
    admin_headers,
) -> None:
    first_conversation = _create_conversation(client, admin_headers)
    second_conversation = _create_conversation(client, admin_headers)
    payload = {"content": "Shared request body"}

    _append_turn(
        client,
        admin_headers,
        first_conversation["id"],
        idempotency_key="cross-conversation-key",
        payload=payload,
    )
    cross_conversation_replay = client.post(
        (f"/v1/generator-conversations/{second_conversation['id']}/turns"),
        headers={
            **admin_headers,
            "Idempotency-Key": "cross-conversation-key",
        },
        json=payload,
    )

    assert cross_conversation_replay.status_code == 409
    assert cross_conversation_replay.json()["detail"] == (
        "Idempotency key was already used for a different conversation or request."
    )
    second_refreshed = client.get(
        (f"/v1/generator-conversations/{second_conversation['id']}"),
        headers=admin_headers,
    )
    assert second_refreshed.status_code == 200
    assert second_refreshed.json()["turns"] == []


def test_concurrent_turn_submissions_with_one_key_create_exactly_one_turn(
    client,
    admin_headers,
) -> None:
    conversation = _create_conversation(client, admin_headers)
    conversation_id = conversation["id"]
    barrier = Barrier(2)

    def submit_once():
        barrier.wait()
        return client.post(
            f"/v1/generator-conversations/{conversation_id}/turns",
            headers={
                **admin_headers,
                "Idempotency-Key": "turn-concurrent",
            },
            json={
                "slot_key": "role_focus",
                "option_id": "records_and_data_quality",
            },
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(lambda _index: submit_once(), range(2)))

    assert [response.status_code for response in responses] == [201, 201]
    assert responses[0].json()["turns"][-1]["id"] == (responses[1].json()["turns"][-1]["id"])
    refreshed = client.get(
        f"/v1/generator-conversations/{conversation_id}",
        headers=admin_headers,
    )
    assert refreshed.status_code == 200
    assert len(refreshed.json()["turns"]) == 1


def test_turn_requires_idempotency_key(client, admin_headers) -> None:
    conversation = _create_conversation(client, admin_headers)
    response = client.post(
        f"/v1/generator-conversations/{conversation['id']}/turns",
        headers=admin_headers,
        json={"content": "A turn without a key"},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Missing Idempotency-Key header"


def test_candidate_and_developer_are_denied_on_every_conversation_endpoint(
    client,
    admin_headers,
) -> None:
    conversation = _create_conversation(client, admin_headers)
    conversation_id = conversation["id"]
    endpoint_cases = (
        ("POST", "/v1/generator-conversations", {}, {}),
        ("GET", "/v1/generator-conversations", None, {}),
        (
            "GET",
            f"/v1/generator-conversations/{conversation_id}",
            None,
            {},
        ),
        (
            "POST",
            f"/v1/generator-conversations/{conversation_id}/turns",
            {"content": "Denied turn"},
            {"Idempotency-Key": "denied-turn"},
        ),
        (
            "POST",
            f"/v1/generator-conversations/{conversation_id}/summarize",
            {},
            {},
        ),
    )

    for role in ("candidate", "developer"):
        denied_headers = _headers(
            role=role,
            tenant_id="tenant_a",
            user_id=f"{role}_generator",
        )
        for method, path, body, extra_headers in endpoint_cases:
            response = client.request(
                method,
                path,
                headers={**denied_headers, **extra_headers},
                json=body,
            )
            assert response.status_code == 403, (
                role,
                method,
                path,
                response.text,
            )


@pytest.mark.parametrize("role", ("hiring_manager", "hiring_specialist"))
def test_hiring_staff_roles_are_admitted_on_every_conversation_endpoint(
    client,
    role: str,
) -> None:
    headers = _headers(
        role=role,
        tenant_id="tenant_a",
        user_id=f"{role}_generator",
    )

    created = client.post(
        "/v1/generator-conversations",
        headers=headers,
        json={},
    )
    assert created.status_code == 201, created.text
    conversation_id = created.json()["id"]

    listed = client.get("/v1/generator-conversations", headers=headers)
    assert listed.status_code == 200, listed.text
    assert conversation_id in {item["id"] for item in listed.json()["items"]}

    detail = client.get(
        f"/v1/generator-conversations/{conversation_id}",
        headers=headers,
    )
    assert detail.status_code == 200, detail.text

    role_turn = client.post(
        f"/v1/generator-conversations/{conversation_id}/turns",
        headers={**headers, "Idempotency-Key": f"{role}-role-turn"},
        json={"slot_key": "role_focus", "use_default": True},
    )
    assert role_turn.status_code == 201, role_turn.text
    core_turn = client.post(
        f"/v1/generator-conversations/{conversation_id}/turns",
        headers={**headers, "Idempotency-Key": f"{role}-core-turn"},
        json={"slot_key": "core_task_description", "use_default": True},
    )
    assert core_turn.status_code == 201, core_turn.text

    summarized = client.post(
        f"/v1/generator-conversations/{conversation_id}/summarize",
        headers=headers,
        json={},
    )
    assert summarized.status_code == 201, summarized.text


def test_collection_and_resource_endpoints_do_not_disclose_foreign_tenant_rows(
    client,
    admin_headers,
) -> None:
    tenant_a_conversation = _create_conversation(client, admin_headers)
    tenant_a_id = tenant_a_conversation["id"]
    ensure_organization("tenant_b")
    tenant_b_headers = _headers(
        role="admin",
        tenant_id="tenant_b",
        user_id="admin_b_generator",
    )

    tenant_b_created = _create_conversation(client, tenant_b_headers)
    assert tenant_b_created["organization_id"] == "tenant_b"

    tenant_b_list = client.get(
        "/v1/generator-conversations",
        headers=tenant_b_headers,
    )
    assert tenant_b_list.status_code == 200
    listed_ids = {item["id"] for item in tenant_b_list.json()["items"]}
    assert tenant_b_created["id"] in listed_ids
    assert tenant_a_id not in listed_ids

    foreign_get = client.get(
        f"/v1/generator-conversations/{tenant_a_id}",
        headers=tenant_b_headers,
    )
    foreign_turn = client.post(
        f"/v1/generator-conversations/{tenant_a_id}/turns",
        headers={
            **tenant_b_headers,
            "Idempotency-Key": "foreign-tenant-turn",
        },
        json={"content": "Foreign tenant turn"},
    )
    foreign_summarize = client.post(
        f"/v1/generator-conversations/{tenant_a_id}/summarize",
        headers=tenant_b_headers,
        json={},
    )

    assert foreign_get.status_code == 404
    assert foreign_turn.status_code == 404
    assert foreign_summarize.status_code == 404


def test_turn_cap_rejects_the_201st_turn_without_breaking_replay(
    client,
    admin_headers,
) -> None:
    conversation = _create_conversation(client, admin_headers)
    conversation_id = conversation["id"]

    for index in range(200):
        response = client.post(
            f"/v1/generator-conversations/{conversation_id}/turns",
            headers={
                **admin_headers,
                "Idempotency-Key": f"turn-cap-{index}",
            },
            json={"content": f"Context turn {index}"},
        )
        assert response.status_code == 201, (index, response.text)

    replay = client.post(
        f"/v1/generator-conversations/{conversation_id}/turns",
        headers={
            **admin_headers,
            "Idempotency-Key": "turn-cap-199",
        },
        json={"content": "Context turn 199"},
    )
    assert replay.status_code == 201
    assert len(replay.json()["turns"]) == 200

    over_limit = client.post(
        f"/v1/generator-conversations/{conversation_id}/turns",
        headers={
            **admin_headers,
            "Idempotency-Key": "turn-cap-200",
        },
        json={"content": "Context turn 200"},
    )
    assert over_limit.status_code == 409
    assert over_limit.json()["detail"] == (
        "Conversation turn limit reached: 200 turns. Summarize this conversation or start a new one."
    )

    refreshed = client.get(
        f"/v1/generator-conversations/{conversation_id}",
        headers=admin_headers,
    )
    assert refreshed.status_code == 200
    assert len(refreshed.json()["turns"]) == 200


@pytest.mark.parametrize(
    "payload",
    (
        {
            "slot_key": "role_focus",
            "option_id": "route_incoming_requests",
        },
        {
            "slot_key": "core_task_description",
            "option_id": "request_triage_and_support",
        },
        {
            "slot_key": "role_focus",
            "option_id": "not_a_fixed_option",
        },
        {"option_id": "request_triage_and_support"},
        {"use_default": True},
    ),
)
def test_invalid_or_cross_slot_answers_are_rejected(
    client,
    admin_headers,
    payload,
) -> None:
    conversation = _create_conversation(client, admin_headers)
    response = client.post(
        f"/v1/generator-conversations/{conversation['id']}/turns",
        headers={
            **admin_headers,
            "Idempotency-Key": "invalid-answer",
        },
        json=payload,
    )

    assert response.status_code == 422
    refreshed = client.get(
        f"/v1/generator-conversations/{conversation['id']}",
        headers=admin_headers,
    )
    assert refreshed.status_code == 200
    assert refreshed.json()["turns"] == []


def test_summarized_conversation_rejects_later_turns(
    client,
    admin_headers,
) -> None:
    conversation = _create_conversation(client, admin_headers)
    conversation_id = conversation["id"]
    _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="summarized-role",
        payload={"slot_key": "role_focus", "use_default": True},
    )
    _append_turn(
        client,
        admin_headers,
        conversation_id,
        idempotency_key="summarized-core",
        payload={
            "slot_key": "core_task_description",
            "use_default": True,
        },
    )
    summarized = client.post(
        f"/v1/generator-conversations/{conversation_id}/summarize",
        headers=admin_headers,
        json={},
    )
    assert summarized.status_code == 201

    summarized_replay = client.post(
        f"/v1/generator-conversations/{conversation_id}/turns",
        headers={
            **admin_headers,
            "Idempotency-Key": "summarized-core",
        },
        json={
            "slot_key": "core_task_description",
            "use_default": True,
        },
    )
    assert summarized_replay.status_code == 201
    assert len(summarized_replay.json()["turns"]) == 2

    late_turn = client.post(
        f"/v1/generator-conversations/{conversation_id}/turns",
        headers={
            **admin_headers,
            "Idempotency-Key": "late-turn",
        },
        json={"content": "Late context"},
    )

    assert late_turn.status_code == 409
    assert late_turn.json()["detail"] == (
        "Cannot add a turn: this conversation has already been summarized. Start a new conversation instead."
    )
    refreshed = client.get(
        f"/v1/generator-conversations/{conversation_id}",
        headers=admin_headers,
    )
    assert refreshed.status_code == 200
    assert len(refreshed.json()["turns"]) == 2
