"""Completed replies retain cause metadata when text or workspace parsing fails."""

from functools import partial
import json

import pytest

from app.core.config import get_settings
from app.providers.llm_call_context import LLMCallContext
from app.providers.litellm_provider import (
    LiteLLMProvider, _default_completion_fn, _extract_workspace_turn_wire,
)
from app.providers.model_catalog import SUPPORTED_MODEL_IDS


@pytest.mark.parametrize("workspace", [False, True], ids=["text", "workspace"])
@pytest.mark.parametrize("metadata", ["usage", "no_usage", "no_metadata"])
def test_completed_empty_reply_logs_cause_without_changing_failure(
    workspace, metadata, monkeypatch, caplog,
):
    response = {"choices": [{"message": {"content": "", "tool_calls": [],
                                         "reasoning_content": "PRIVATE_REASONING"}}],
                "untrusted": "PRIVATE_RAW_BODY"}
    if metadata != "no_metadata":
        response["choices"][0]["finish_reason"] = "length"
    if metadata == "usage":
        response["usage"] = {"prompt_tokens": 11, "completion_tokens": 9, "total_tokens": 20,
                             "completion_tokens_details": {"reasoning_tokens": 7}}
    calls, records = [], []

    def completion(**kwargs):
        calls.append(kwargs)
        return response

    monkeypatch.setattr(get_settings(), "litellm_base_url", "https://gateway.invalid/v1")
    monkeypatch.setattr(get_settings(), "litellm_api_key", "sk-test")
    monkeypatch.setattr("litellm.completion", completion)
    monkeypatch.setattr("app.db.llm_call_records.record_llm_call", lambda **kwargs: records.append(kwargs))
    provider = LiteLLMProvider(agent_type="assistant", available_models=set(SUPPORTED_MODEL_IDS),
                              completion_fn=_default_completion_fn)
    parser = partial(_extract_workspace_turn_wire, allowed_tool_names=frozenset()) if workspace else None
    context = LLMCallContext(tenant_id="tenant_a", purpose="candidate_workspace_assistant_turn")

    with caplog.at_level("INFO", logger="aiw.llm"), pytest.raises(RuntimeError) as caught:
        provider._invoke("", context=context, response_parser=parser)

    assert type(caught.value) is RuntimeError
    assert str(caught.value) == "provider_litellm_empty_response"
    assert len(calls) == len(records) == 1
    events = [json.loads(row.message) for row in caplog.records if row.name == "aiw.llm"]
    assert [row["event"] for row in events] == ["llm_call_started", "llm_call_failed"]
    failed = events[-1]
    assert failed["provider_error_code"] == "provider_litellm_empty_response"
    assert failed["error"] == "RuntimeError" and failed["attempts"] == 1
    assert failed["purpose"] == context.purpose
    assert failed["call_id"] and failed["trace_id"]
    assert failed["elapsed_ms"] >= 0
    if metadata == "no_metadata":
        assert "finish_reason" not in failed
    else:
        assert failed["finish_reason"] == records[0]["finish_reason"] == "length"
    if metadata == "usage":
        assert failed["prompt_tokens"] == records[0]["prompt_tokens"] == 11
        assert failed["completion_tokens"] == records[0]["completion_tokens"] == 9
        assert failed["reasoning_tokens"] == 7
    else:
        assert all(key not in failed for key in ("prompt_tokens", "completion_tokens", "reasoning_tokens"))
        assert records[0]["prompt_tokens"] is records[0]["completion_tokens"] is None
    assert "PRIVATE" not in caplog.text
