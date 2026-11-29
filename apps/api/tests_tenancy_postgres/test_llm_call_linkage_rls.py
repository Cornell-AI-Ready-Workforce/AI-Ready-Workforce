from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import sessionmaker

from app.core.principal_context import PrincipalContext, with_principal
from app.db.session import register_principal_session_listener
from app.models.model_calls import LLMCallRecordModel
from app.providers.llm_call_context import LLMCallContext
from app.db import llm_call_records


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_tool_link_updates_only_the_principals_tenant(runtime_engine, monkeypatch):
    factory = sessionmaker(bind=runtime_engine)
    register_principal_session_listener(factory)
    monkeypatch.setattr(llm_call_records, "get_session_for_tenant", lambda tenant_id: factory())
    tenant_a, tenant_b = "link_a_" + uuid4().hex, "link_b_" + uuid4().hex
    context = LLMCallContext(
        tenant_id=tenant_a, purpose="candidate_assistant", session_id=str(uuid4()),
        assistant_turn_id=str(uuid4()), request_message_id=str(uuid4()), step_index=2,
    )
    for tenant_id in (tenant_a, tenant_b):
        llm_call_records.record_llm_call(
            agent_type="assistant", provider="test", model_id_called="test", model_id_served="test",
            context=replace(context, tenant_id=tenant_id), request_fingerprint="a" * 64,
            request_params={}, raw_response_body="{}", latency_ms=1,
        )
    invocation_id = str(uuid4())
    principal = PrincipalContext(tenant_id=tenant_a, user_id="candidate", actor_type="candidate_session", roles=("candidate",))
    with with_principal(principal), factory() as db:
        assert db.scalar(text("SELECT current_user")) == "aiw_app_test"
        assert db.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")).one() == (False, False)
        assert db.execute(text("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = 'llm_call_records'")).one() == (True, True)
        llm_call_records.link_llm_call_tool_invocation(replace(context, tool_invocation_id=invocation_id))
        rows = db.scalars(select(LLMCallRecordModel).where(LLMCallRecordModel.session_id == context.session_id)).all()
        assert [(row.tenant_id, row.tool_invocation_id) for row in rows] == [(tenant_a, invocation_id)]
    with with_principal(replace(principal, tenant_id=tenant_b)), factory() as db:
        row = db.scalars(select(LLMCallRecordModel).where(LLMCallRecordModel.session_id == context.session_id)).one()
        assert row.tenant_id == tenant_b
        assert row.assistant_turn_id == context.assistant_turn_id
        assert row.step_index == context.step_index
        assert row.tool_invocation_id is None
