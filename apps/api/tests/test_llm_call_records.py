from sqlalchemy import select
from dataclasses import replace

from app.db.session import SessionLocal
from app.models.model_calls import LLMCallRecordModel
from app.providers.llm_call_context import LLMCallContext
from app.db.llm_call_records import record_llm_call
from app.services.research_exports import _llm_call_record


def test_call_linkage_persists_and_exports_without_changing_other_callers(client):
    linkage = {
        "assistant_turn_id": "turn-1",
        "request_message_id": "message-1",
        "step_index": 2,
        "tool_invocation_id": "invocation-1",
    }
    for purpose, fields in (("candidate_assistant", linkage), ("score", {})):
        context = LLMCallContext(tenant_id="tenant_a", purpose=purpose, **fields)
        record_llm_call(
            agent_type="assistant" if fields else "evaluator",
            provider="test", model_id_called="test", model_id_served="test",
            context=context, request_fingerprint="a" * 64, request_params={},
            raw_response_body="{}", latency_ms=1,
        )
    with SessionLocal() as db:
        rows = db.scalars(select(LLMCallRecordModel)).all()
        assert len(rows) == 2
        for row in rows:
            expected = linkage if row.purpose == "candidate_assistant" else dict.fromkeys(linkage)
            assert {key: getattr(row, key) for key in linkage} == expected
            exported = _llm_call_record(row)
            assert {key: exported[key] for key in linkage} == expected


def test_tool_link_only_updates_the_matching_tenant_turn_and_step(client):
    from app.db.llm_call_records import link_llm_call_tool_invocation
    from app.services.org_directory import ensure_organization

    ensure_organization("tenant_b")
    context = LLMCallContext(
        tenant_id="tenant_a", purpose="candidate_assistant", session_id="session-1",
        assistant_turn_id="turn-1", request_message_id="message-1", step_index=0,
    )
    for item in (context, replace(context, tenant_id="tenant_b"), replace(context, session_id="session-2"),
                 replace(context, assistant_turn_id="turn-2"), replace(context, request_message_id="message-2"),
                 replace(context, step_index=1)):
        record_llm_call(
            agent_type="assistant", provider="test", model_id_called="test", model_id_served="test",
            context=item, request_fingerprint="a" * 64, request_params={}, raw_response_body="{}", latency_ms=1,
        )
    linked_context = replace(context, tool_invocation_id="invocation-1")
    link_llm_call_tool_invocation(linked_context)
    link_llm_call_tool_invocation(linked_context)
    with SessionLocal() as db:
        rows = db.scalars(select(LLMCallRecordModel)).all()
        linked = [row for row in rows if row.tool_invocation_id is not None]
        assert len(rows) == 6
        assert len(linked) == 1
        assert linked[0].tenant_id == "tenant_a"
        assert linked[0].session_id == "session-1"
        assert linked[0].assistant_turn_id == "turn-1"
        assert linked[0].request_message_id == "message-1"
        assert linked[0].step_index == 0
        assert linked[0].tool_invocation_id == "invocation-1"
