from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from app.core.principal_context import (
    PlatformOperatorContext,
    PrincipalContext,
    get_current_principal,
    with_principal,
)
from app.db import llm_call_records
from app.providers.llm_call_context import LLMCallContext


def _record_call(context):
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


@pytest.mark.parametrize("write", [_record_call, llm_call_records.link_llm_call_tool_invocation])
@pytest.mark.parametrize(
    "principal",
    [
        PrincipalContext(tenant_id="tenant_a", user_id="staff-a", actor_type="staff"),
        PlatformOperatorContext(subject="operator"),
    ],
)
def test_bound_principal_without_matching_tenant_is_rejected_before_database_access(monkeypatch, principal, write):
    route = Mock()
    monkeypatch.setattr(llm_call_records, "get_session_for_tenant", route)

    with with_principal(principal):
        with pytest.raises(ValueError, match=r"Model call recording requires a principal for the call's tenant"):
            write(LLMCallContext(tenant_id="tenant_b", purpose="candidate_assistant"))
        assert get_current_principal() is principal

    route.assert_not_called()


@pytest.mark.parametrize("bind_principal", [True, False])
def test_record_call_preserves_matching_principal_or_binds_worker_when_unbound(monkeypatch, bind_principal):
    tenant = "tenant_a"
    principal = PrincipalContext(tenant_id=tenant, user_id="candidate-a", actor_type="candidate_session")
    bound_principal = principal if bind_principal else None
    expected = bound_principal or PrincipalContext(
        tenant_id=tenant, user_id="llm-call-recorder", actor_type="worker", roles=("worker",)
    )
    seen = []
    db = Mock()
    db.get_bind.return_value.dialect.name = "sqlite"

    def open_session(tenant_id):
        seen.append((tenant_id, get_current_principal()))
        return nullcontext(db)

    monkeypatch.setattr(llm_call_records, "get_session_for_tenant", open_session)

    with with_principal(bound_principal):
        _record_call(LLMCallContext(tenant_id=tenant, purpose="candidate_assistant"))
        assert get_current_principal() is bound_principal

    assert seen == [(tenant, expected)]
    if bind_principal:
        assert seen[0][1] is principal
    db.commit.assert_called_once()
