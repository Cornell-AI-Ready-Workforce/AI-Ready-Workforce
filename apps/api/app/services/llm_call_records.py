from __future__ import annotations

from app.schemas.contracts import LLMUsageByAgentType, LLMUsageDiagnostics
from app.db.llm_call_records import usage_by_agent_for_session


def llm_usage_diagnostics_for_session(*, tenant_id: str, session_id: str) -> LLMUsageDiagnostics:
    buckets = usage_by_agent_for_session(tenant_id=tenant_id, session_id=session_id)
    return LLMUsageDiagnostics(
        total_calls=sum(bucket.total_calls for bucket in buckets),
        prompt_tokens=sum(bucket.prompt_tokens for bucket in buckets),
        completion_tokens=sum(bucket.completion_tokens for bucket in buckets),
        total_tokens=sum(bucket.total_tokens for bucket in buckets),
        by_agent_type=[
            LLMUsageByAgentType(
                agent_type=bucket.agent_type,
                total_calls=bucket.total_calls,
                prompt_tokens=bucket.prompt_tokens,
                completion_tokens=bucket.completion_tokens,
                total_tokens=bucket.total_tokens,
            )
            for bucket in buckets
        ],
    )
