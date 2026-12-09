from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.core.principal_context import PrincipalContext, get_current_principal, with_principal
from app.db import llm_call_records
from app.db.session import register_principal_session_listener
from app.models.model_calls import LLMCallRecordModel
from app.providers.llm_call_context import LLMCallContext

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_record_call_cannot_replace_the_principal_to_write_for_another_tenant(runtime_engine, monkeypatch):
    factory = sessionmaker(bind=runtime_engine)
    register_principal_session_listener(factory)
    monkeypatch.setattr(llm_call_records, "get_session_for_tenant", lambda _tenant_id: factory())
    tenant_a, tenant_b = "recorder_a_" + uuid4().hex, "recorder_b_" + uuid4().hex
    principal_a = PrincipalContext(tenant_id=tenant_a, user_id="worker-a", actor_type="worker")
    principal_b = PrincipalContext(tenant_id=tenant_b, user_id="worker-b", actor_type="worker")
    count = select(func.count()).select_from(LLMCallRecordModel).where(LLMCallRecordModel.tenant_id == tenant_b)
    context = LLMCallContext(tenant_id=tenant_b, purpose="candidate_assistant")

    with with_principal(principal_a):
        with pytest.raises(ValueError, match=r"Model call recording requires a principal for the call's tenant"):
            llm_call_records.record_llm_call(
                agent_type="assistant",
                provider="test",
                model_id_called="test",
                model_id_served="test",
                context=context,
                request_fingerprint="a" * 64,
                request_params={},
                raw_response_body="{}",
                latency_ms=1,
            )
        assert get_current_principal() is principal_a

    with with_principal(principal_b), factory() as db:
        assert db.scalar(count) == 0
