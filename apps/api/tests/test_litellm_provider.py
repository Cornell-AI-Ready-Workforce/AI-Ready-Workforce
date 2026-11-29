import base64
import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import ProgrammingError

from helpers import ensure_session
from app.core.config import get_settings
from app.core.principal_context import PrincipalContext, get_current_principal
from app.db.session import SessionLocal
from app.models.model_calls import LLMCallRecordModel
from app.providers.contracts import AssistantToolDefinition, AssistantToolExchange
from app.providers.llm_call_context import (
    EXCLUDED_SIM_LLM_CALL_CONTEXT, LLMCallAttempt, LLMCallContext, current_llm_call_attempt,
    current_llm_progress,
)
from app.providers.litellm_provider import LiteLLMProvider, _default_completion_fn, _extract_workspace_turn_wire
from app.providers.model_catalog import SUPPORTED_MODEL_IDS
from app.db import llm_call_records
from app.services.score_run import RubricProvenance, record_score_run


THREE_MODEL_AVAILABLE = {
    "nto.gemini-3.1-pro-preview-customtools",
    "nto.gemini-3.8-flash",
    "nto.gemini-live-2.5-flash-native-audio",
}
THREE_MODEL_RESOLVED = {
    "gemini/gemini-3.1-pro-preview": "nto.gemini-3.1-pro-preview-customtools",
    "gemini/gemini-3.8-flash": "nto.gemini-3.8-flash",
}


def _base_settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "litellm_base_url", "https://litellm.local/v1")
    monkeypatch.setattr(settings, "litellm_api_key", "sk-test")
    monkeypatch.setattr(settings, "provider_request_timeout_seconds", 45.0)
    return settings


# evaluate_structured is the evaluator call that the live card writer and feedback chat make.
_SCORE_SCHEMA = {
    "type": "object",
    "properties": {"key": {"type": "string"}, "score": {"type": "integer"}},
    "required": ["key", "score"],
    "additionalProperties": False,
}


@pytest.mark.parametrize("final_failure", [False, True])
def test_each_transport_attempt_reports_progress_before_retry_or_exit(monkeypatch, final_failure):
    import litellm
    import tenacity

    attempts = 0
    progress = []

    def completion(**kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise litellm.APIConnectionError(message="test failure", llm_provider="openai", model="test")
        assert progress == [1]
        if final_failure:
            raise ValueError("test failure")
        return {}

    monkeypatch.setattr(litellm, "completion", completion)
    monkeypatch.setattr(tenacity, "wait_exponential", lambda **kwargs: tenacity.wait_none())
    token = current_llm_progress.set(lambda: progress.append(attempts))
    try:
        if final_failure:
            with pytest.raises(ValueError, match="^test failure$"):
                _default_completion_fn(model="test", timeout=480, num_retries=1)
        else:
            assert _default_completion_fn(model="test", timeout=480, num_retries=1) == {}
    finally:
        current_llm_progress.reset(token)
    assert progress == [1, 2]


def test_three_model_catalog_rejects_unserved_supported_override(monkeypatch):
    _base_settings(monkeypatch)

    with pytest.raises(RuntimeError, match="^provider_model_unavailable$"):
        LiteLLMProvider(
            agent_type="assistant",
            model_override="chatgpt/gpt-5.2",
            available_models=THREE_MODEL_AVAILABLE,
            resolved_models_by_supported=THREE_MODEL_RESOLVED,
        )


def test_three_model_catalog_rejects_unsupported_override(monkeypatch):
    _base_settings(monkeypatch)

    with pytest.raises(RuntimeError, match="^provider_model_not_allowed$"):
        LiteLLMProvider(
            agent_type="assistant",
            model_override="not-a-model",
            available_models=THREE_MODEL_AVAILABLE,
            resolved_models_by_supported=THREE_MODEL_RESOLVED,
        )


@pytest.mark.parametrize("header_source", ["additional_headers", "_response_headers", None])
def test_gateway_metadata_is_returned_recorded_and_logged(monkeypatch, caplog, header_source):
    import litellm

    _base_settings(monkeypatch)
    response = litellm.ModelResponse(id="upstream-response", choices=[{"message": {"content": "ok"}}])
    response._hidden_params = {"litellm_call_id": "client-only-id"}
    expected = dict(gateway_call_id="gateway-call", upstream_response_id="upstream-response",
                    gateway_duration_ms=1441, gateway_overhead_ms=135, gateway_attempted_retries=2,
                    gateway_attempted_fallbacks=0, upstream_model="vertex_ai/gemini-3.8-flash")
    headers = {"x-litellm-call-id": "gateway-call", "x-litellm-response-duration-ms": "1441.457",
               "x-litellm-overhead-duration-ms": "134.8191", "x-litellm-attempted-retries": "2",
               "x-litellm-version": "gateway-test-version",
               "x-litellm-attempted-fallbacks": "0", "x-litellm-model-name": "vertex_ai/gemini-3.8-flash",
               "x-litellm-key-spend": "private-spend", "x-litellm-key-max-budget": "private-budget",
               "set-cookie": "private-cookie", "x-litellm-api-key": "private-key"}
    if header_source == "additional_headers":
        response._hidden_params["additional_headers"] = {f"llm_provider-{key}": value for key, value in headers.items()}
    elif header_source:
        response._response_headers = headers
    else:
        response.id = None
        expected = dict.fromkeys(expected)
    recorded = {}
    monkeypatch.setattr(llm_call_records, "record_llm_call", lambda **kwargs: recorded.update(kwargs))
    provider = LiteLLMProvider(agent_type="assistant", completion_fn=lambda **kwargs: response,
                              available_models=set(SUPPORTED_MODEL_IDS))
    caplog.set_level("INFO", logger="aiw.llm")

    output = provider.contextual_hint("Hint", context=LLMCallContext(tenant_id="tenant_a", purpose="assistant_hint"))

    assert output.content == "ok"
    assert {key: getattr(output, key) for key in expected} == expected
    assert {key: recorded[key] for key in expected} == expected
    completed = [json.loads(record.message) for record in caplog.records if record.name == "aiw.llm"
                 and json.loads(record.message)["event"] == "llm_call_completed"]
    assert len(completed) == 1
    for key in ("gateway_call_id", "gateway_duration_ms", "gateway_attempted_fallbacks"):
        if expected[key] is None:
            assert key not in completed[0]
        else:
            assert completed[0][key] == expected[key]
    if header_source is None:
        assert "gateway_version" not in completed[0]
        assert "gateway_attempted_retries" not in completed[0]
    else:
        assert completed[0]["gateway_version"] == headers["x-litellm-version"]
        assert completed[0]["gateway_attempted_retries"] == 2
    for secret in ("private-spend", "private-budget", "private-cookie", "private-key", "client-only-id"):
        assert secret not in json.dumps(recorded, default=str)
        assert secret not in caplog.text


@pytest.mark.parametrize("value", ["bad", "NaN", "-1", "2147483648"])
def test_malformed_gateway_numbers_do_not_fail_completed_calls(monkeypatch, caplog, value):
    _base_settings(monkeypatch)
    response = {"choices": [{"message": {"content": "ok"}}], "_response_headers": {
        "x-litellm-response-duration-ms": value, "x-litellm-overhead-duration-ms": value,
        "x-litellm-attempted-retries": value, "x-litellm-attempted-fallbacks": value}}
    provider = LiteLLMProvider(agent_type="assistant", completion_fn=lambda **kwargs: response,
                              available_models=set(SUPPORTED_MODEL_IDS))

    with caplog.at_level("INFO", logger="aiw.llm"):
        output = provider.contextual_hint("Hint", context=EXCLUDED_SIM_LLM_CALL_CONTEXT)

    assert output.content == "ok"
    assert output.gateway_duration_ms is None
    assert output.gateway_overhead_ms is None
    assert output.gateway_attempted_retries is None
    assert output.gateway_attempted_fallbacks is None
    completed = next(json.loads(record.getMessage()) for record in caplog.records
                     if record.name == "aiw.llm" and json.loads(record.getMessage())["event"] == "llm_call_completed")
    assert completed.get("gateway_attempted_retries") is None


@pytest.mark.parametrize("role,reasoning_tokens", [(None, None), ("hedge", 5)])
def test_call_logs_include_usage_transport_and_known_hedge_role(monkeypatch, caplog, role, reasoning_tokens):
    import litellm

    _base_settings(monkeypatch)
    usage = dict(prompt_tokens=11, completion_tokens=7, total_tokens=18)
    if reasoning_tokens is not None:
        usage["completion_tokens_details"] = dict(reasoning_tokens=reasoning_tokens)
    response = litellm.ModelResponse(choices=[{"message": {"content": "private response"}}], usage=usage)
    monkeypatch.setattr(llm_call_records, "record_llm_call", lambda **kwargs: None)
    provider = LiteLLMProvider(agent_type="evaluator", completion_fn=lambda **kwargs: response,
                              available_models=set(SUPPORTED_MODEL_IDS))
    caplog.set_level("INFO", logger="aiw.llm")
    attempt = LLMCallAttempt(hedge_role=role) if role else None
    token = current_llm_call_attempt.set(attempt)
    try:
        provider.evaluate_structured("private prompt", response_schema={"type": "object", "properties": {}},
            context=LLMCallContext(tenant_id="tenant_a", purpose="deliverables_ledger"),
            request_timeout_seconds=480.0, max_retries=0, num_retries=0)
        if attempt:
            attempt.finish(winner=True)
    finally:
        current_llm_call_attempt.reset(token)

    started, completed = [json.loads(row.message) for row in caplog.records if row.name == "aiw.llm"]
    assert started["event"] == "llm_call_started"
    assert started["request_timeout_seconds"] == 480.0
    assert started["num_retries"] == 0
    assert completed["event"] == "llm_call_completed"
    assert started.get("hedge_role") == completed.get("hedge_role") == role
    assert completed["prompt_tokens"] == 11
    assert completed["completion_tokens"] == 7
    assert completed["request_timeout_seconds"] == 480.0
    assert completed["num_retries"] == 0
    if reasoning_tokens is None:
        assert "reasoning_tokens" not in completed
    else:
        assert completed["reasoning_tokens"] == reasoning_tokens
    assert "private prompt" not in caplog.text and "private response" not in caplog.text


def test_fractional_gateway_counts_and_oversized_identifiers_are_ignored(monkeypatch, caplog):
    _base_settings(monkeypatch)
    response = {"id": "u" * 129, "choices": [{"message": {"content": "ok"}}], "_response_headers": {
        "x-litellm-call-id": "g" * 65, "x-litellm-model-name": "m" * 129,
        "x-litellm-attempted-retries": "1.5", "x-litellm-attempted-fallbacks": "1.5"}}
    provider = LiteLLMProvider(agent_type="assistant", completion_fn=lambda **kwargs: response,
                              available_models=set(SUPPORTED_MODEL_IDS))
    with caplog.at_level("INFO", logger="aiw.llm"):
        output = provider.contextual_hint("Hint", context=EXCLUDED_SIM_LLM_CALL_CONTEXT)
    assert output.gateway_call_id is None
    assert output.upstream_response_id is None
    assert output.upstream_model is None
    assert output.gateway_attempted_retries is None
    assert output.gateway_attempted_fallbacks is None
    completed = next(json.loads(record.getMessage()) for record in caplog.records
                     if record.name == "aiw.llm" and json.loads(record.getMessage())["event"] == "llm_call_completed")
    assert completed.get("gateway_attempted_retries") is None


def test_workspace_tool_call_preserves_accompanying_text(monkeypatch):
    _base_settings(monkeypatch)
    captured = {}

    def _completion(**kwargs):
        captured.update(kwargs)
        return {
            "choices": [
                {
                    "message": {
                        "content": "The remaining deliverable is the kickoff agenda.",
                        "tool_calls": [
                            {
                                "id": "call_patch_with_note",
                                "type": "function",
                                "function": {
                                    "name": "patch",
                                    "arguments": json.dumps({"files": []}),
                                },
                            }
                        ],
                    }
                }
            ]
        }

    provider = LiteLLMProvider(
        agent_type="assistant",
        max_retries=0,
        completion_fn=_completion,
        available_models=set(SUPPORTED_MODEL_IDS),
    )

    output = provider.workspace_turn(
        "Prepare the requested change.",
        tools=(
            AssistantToolDefinition(
                name="patch",
                description="Prepare a patch.",
                parameters={"type": "object"},
            ),
        ),
        context=EXCLUDED_SIM_LLM_CALL_CONTEXT,
    )

    assert captured["parallel_tool_calls"] is False
    assert captured["custom_llm_provider"] == "openai"
    assert output.kind == "tool_call"
    assert output.text == "The remaining deliverable is the kickoff agenda."


def test_workspace_replay_preserves_thought_signature_bytes(monkeypatch):
    _base_settings(monkeypatch)
    stored_call_id = "call_read_7__thought__AbC012+/9=="
    exchange = AssistantToolExchange(
        tool_call_id=stored_call_id,
        tool_name="read",
        arguments={"file_id": "file_1"},
        output={"content": ""},
    )
    captured = {}

    def _completion(**kwargs):
        captured.update(kwargs)
        return {"choices": [{"message": {"content": "ok"}}]}

    provider = LiteLLMProvider(
        agent_type="assistant",
        completion_fn=_completion,
        available_models=set(SUPPORTED_MODEL_IDS),
    )
    provider.workspace_turn(
        "",
        tools=(AssistantToolDefinition(name="read", description="", parameters={"type": "object"}),),
        tool_history=(exchange,),
        context=EXCLUDED_SIM_LLM_CALL_CONTEXT,
    )

    messages = captured["messages"]
    assert messages[1]["tool_calls"][0]["id"].encode("utf-8") == stored_call_id.encode("utf-8")
    assert messages[2]["tool_call_id"].encode("utf-8") == stored_call_id.encode("utf-8")


def test_audio_transcription_uses_input_audio_and_redacted_runtime_accounting(
    monkeypatch,
):
    _base_settings(monkeypatch)
    captured_request: dict = {}
    captured_record: dict = {}
    audio_bytes = b"synthetic-webm-audio"

    def _completion(**kwargs):
        captured_request.update(kwargs)
        return {
            "id": "chatcmpl-transcription-1",
            "model": kwargs["model"],
            "choices": [{"message": {"content": "Exact spoken words."}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 4, "total_tokens": 9},
        }

    monkeypatch.setattr(
        "app.db.llm_call_records.record_llm_call",
        lambda **kwargs: captured_record.update(kwargs),
    )
    provider = LiteLLMProvider(
        agent_type="assistant",
        model_override="gemini/gemini-3.8-flash",
        max_retries=0,
        completion_fn=_completion,
        available_models=set(SUPPORTED_MODEL_IDS),
    )
    context = LLMCallContext(
        tenant_id="tenant_a",
        session_id="session-dictation",
        purpose="workspace_dictation",
    )

    output = provider.transcribe_audio(
        audio_bytes,
        audio_format="webm",
        context=context,
    )

    assert output.content == "Exact spoken words."
    assert output.provider == "litellm"
    assert output.model == "gemini/gemini-3.8-flash"
    assert "temperature" not in captured_request
    assert captured_request["max_retries"] == 0
    assert captured_request["num_retries"] == 0
    assert captured_request["custom_llm_provider"] == "openai"
    assert "response_format" not in captured_request
    assert captured_request["messages"] == [
        {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": "Transcribe this audio verbatim. Output only the transcript text.",
                },
                {
                    "type": "input_audio",
                    "input_audio": {
                        "data": base64.b64encode(audio_bytes).decode("ascii"),
                        "format": "webm",
                    },
                },
            ],
        }
    ]
    assert captured_record["context"] is context
    assert captured_record["context"].purpose == "workspace_dictation"
    assert captured_record["raw_response_body"] == ""
    recorded_params = json.dumps(captured_record["request_params"])
    assert base64.b64encode(audio_bytes).decode("ascii") not in recorded_params
    assert "[REDACTED_AUDIO]" in recorded_params


def test_codesign_provider_applies_per_request_timeout_without_leaking_to_plain_call(
    monkeypatch,
):
    _base_settings(monkeypatch)
    captured: list[dict] = []

    def _completion(**kwargs):
        captured.append(kwargs)
        return {"choices": [{"message": {"content": "model-generated-content"}}]}

    generation_provider = LiteLLMProvider(
        agent_type="codesign",
        max_retries=0,
        request_timeout_seconds=180.0,
        completion_fn=_completion,
        available_models=set(SUPPORTED_MODEL_IDS),
    )
    plain_provider = LiteLLMProvider(
        agent_type="codesign",
        completion_fn=_completion,
        available_models=set(SUPPORTED_MODEL_IDS),
    )

    generation_provider.generate_variant(
        "Generate variant.", context=EXCLUDED_SIM_LLM_CALL_CONTEXT
    )
    generation_provider.generate_rubric(
        "Generate rubric.", context=EXCLUDED_SIM_LLM_CALL_CONTEXT
    )
    plain_provider.generate_variant(
        "Plain codesign call.", context=EXCLUDED_SIM_LLM_CALL_CONTEXT
    )

    assert [call.get("max_retries") for call in captured] == [0, 0, None]
    assert [call["timeout"] for call in captured] == [180.0, 180.0, 45.0]


def test_litellm_provider_persists_raw_call_record_with_usage(monkeypatch, client, caplog):
    _base_settings(monkeypatch)
    raw_content = '{"key":"delegation","score":4}'

    def _completion(**kwargs):
        return {
            "id": "resp_raw_1",
            "model": kwargs["model"],
            "choices": [{"message": {"content": raw_content}}],
            "usage": {
                "prompt_tokens": 11,
                "completion_tokens": 7,
                "total_tokens": 18,
            },
        }

    provider = LiteLLMProvider(
        agent_type="evaluator",
        model_override="anthropic/claude-opus-4-6",
        completion_fn=_completion,
        available_models={"bedrock/global.anthropic.claude-opus-4-6-v1"},
        resolved_models_by_supported={
            "anthropic/claude-opus-4-6": "bedrock/global.anthropic.claude-opus-4-6-v1"
        },
    )
    context = LLMCallContext(
        tenant_id="tenant_a",
        purpose="steps_cards",
        session_id="session-raw",
        job_id="job-raw",
        case_id="case-raw",
        case_version="case-v1",
        rubric_version="rubric-v1",
        scorer_version="0.2.0",
        prompt_pack_version="prompt-pack-v1",
    )

    caplog.set_level("INFO", logger="aiw.llm")
    output = provider.evaluate_structured("score this response", response_schema=_SCORE_SCHEMA, context=context)

    with SessionLocal() as db:
        records = db.execute(select(LLMCallRecordModel)).scalars().all()

    assert output.content == raw_content
    assert len(records) == 1
    record = records[0]
    assert record.tenant_id == "tenant_a"
    assert record.agent_type == "evaluator"
    assert record.provider == "litellm"
    assert record.model_id_called == "anthropic/claude-opus-4-6"
    assert record.model_id_served == "bedrock/global.anthropic.claude-opus-4-6-v1"
    assert record.session_id == "session-raw"
    assert record.job_id == "job-raw"
    assert record.case_id == "case-raw"
    assert record.purpose == "steps_cards"
    assert "prompt_hash" not in LLMCallRecordModel.__table__.c
    assert "delegation" in record.raw_response_body
    assert "resp_raw_1" in record.raw_response_body
    assert record.latency_ms >= 1
    assert record.prompt_tokens == 11
    assert record.completion_tokens == 7
    assert record.total_tokens == 18
    assert record.request_params["prompt_messages"] == [
        {
            "role": "system",
            "content": "You are AI-Ready Workforce's assessment evaluator.",
        },
        {"role": "user", "content": "score this response"},
    ]
    assert raw_content not in "\n".join(record.getMessage() for record in caplog.records)


def test_parallel_dimension_call_records_use_thread_scoped_tenant_sessions(monkeypatch, client, caplog):
    _base_settings(monkeypatch)
    raw_content = '{"key":"delegation","score":4,"rationale":"ok","failure_modes_matched":[],"confidence":0.8}'
    session_id = str(uuid4())
    original_get_session_for_tenant = llm_call_records.get_session_for_tenant

    def _principal_required_session(tenant_id: str):
        principal = get_current_principal()
        if not isinstance(principal, PrincipalContext) or principal.tenant_id != tenant_id:
            raise ProgrammingError(None, None, RuntimeError("missing tenant principal"))
        return original_get_session_for_tenant(tenant_id)

    monkeypatch.setattr(llm_call_records, "get_session_for_tenant", _principal_required_session)

    def _completion(**kwargs):
        return {
            "id": f"resp_{uuid4().hex}",
            "model": kwargs["model"],
            "choices": [{"message": {"content": raw_content}}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5},
        }

    provider = LiteLLMProvider(
        agent_type="evaluator",
        model_override="anthropic/claude-opus-4-6",
        completion_fn=_completion,
        available_models={"anthropic/claude-opus-4-6"},
    )
    context = LLMCallContext(
        tenant_id="tenant_a",
        purpose="steps_cards",
        session_id=session_id,
        job_id="job-parallel",
        case_id="case-parallel",
        rubric_version="pro-intake-kickoff-v1",
        scorer_version="0.2.0",
    )

    caplog.set_level("WARNING", logger="aiw.llm")
    with ThreadPoolExecutor(max_workers=5) as executor:
        outputs = list(executor.map(
            lambda i: provider.evaluate_structured(f"score dimension {i}", response_schema=_SCORE_SCHEMA, context=context),
            range(5),
        ))

    with SessionLocal() as db:
        persisted = db.execute(
            select(func.count())
            .select_from(LLMCallRecordModel)
            .where(
                LLMCallRecordModel.session_id == session_id,
                LLMCallRecordModel.purpose == "steps_cards",
            )
        ).scalar_one()

    assert [output.content for output in outputs] == [raw_content] * 5
    assert persisted == 5
    assert not [record for record in caplog.records if "llm_call_record_failed" in record.getMessage()]


def test_litellm_provider_record_failure_logs_warning_and_rejects_success(monkeypatch, caplog):
    _base_settings(monkeypatch)
    raw_content = "usable provider text"
    raw_prompt = "assistant prompt with private details"

    def _completion(**kwargs):
        return {
            "id": "resp_record_failure",
            "model": kwargs["model"],
            "choices": [{"message": {"content": raw_content}}],
            "usage": {
                "prompt_tokens": 3,
                "completion_tokens": 4,
                "total_tokens": 7,
            },
        }

    def _record_raises(**kwargs):
        raise RuntimeError("db unavailable")

    monkeypatch.setattr("app.db.llm_call_records.record_llm_call", _record_raises)
    provider = LiteLLMProvider(
        agent_type="assistant",
        completion_fn=_completion,
        available_models=set(SUPPORTED_MODEL_IDS),
    )
    context = LLMCallContext(
        tenant_id="tenant_a",
        purpose="assistant_hint",
        session_id="session-record-failure",
        job_id="job-record-failure",
    )

    caplog.set_level("WARNING", logger="aiw.llm")
    with pytest.raises(RuntimeError, match="db unavailable"):
        provider.contextual_hint(raw_prompt, context=context)

    warning_messages = [
        record.getMessage()
        for record in caplog.records
        if record.levelname == "WARNING" and "llm_call_record_failed" in record.getMessage()
    ]
    assert len(warning_messages) == 1
    assert "RuntimeError" in warning_messages[0]
    assert "error_code" not in json.loads(warning_messages[0])
    assert raw_content not in warning_messages[0]
    assert raw_prompt not in warning_messages[0]


def test_xhigh_is_rejected_for_models_not_allowlisted(monkeypatch):
    _base_settings(monkeypatch)

    with pytest.raises(RuntimeError, match="provider_reasoning_effort_not_supported"):
        LiteLLMProvider(
            agent_type="codesign",
            model_override="gemini/gemini-3.1-pro-preview",
            reasoning_effort="xhigh",
            completion_fn=lambda **kwargs: kwargs,
            available_models=set(SUPPORTED_MODEL_IDS),
        )


def test_claude_46_maps_thinking_budget(monkeypatch):
    _base_settings(monkeypatch)
    captured: dict = {}

    def _completion(**kwargs):
        captured.update(kwargs)
        return {"choices": [{"message": {"content": "json-response"}}]}

    provider = LiteLLMProvider(
        agent_type="codesign",
        model_override="anthropic/claude-opus-4-6",
        thinking_budget_tokens=2048,
        completion_fn=_completion,
        available_models=set(SUPPORTED_MODEL_IDS),
    )

    output = provider.generate_variant(
        "Generate this assessment variant.",
        context=EXCLUDED_SIM_LLM_CALL_CONTEXT,
    )

    assert output.model == "anthropic/claude-opus-4-6"
    assert captured["custom_llm_provider"] == "openai"
    assert captured["extra_body"] == {"thinking": {"type": "enabled", "budget_tokens": 2048}}
    assert "reasoning_effort" not in captured
    assert "response_format" not in captured
    assert captured["messages"][0]["content"] == "Generate this assessment variant."


def test_claude_46_evaluator_omits_thinking_for_json_mode(monkeypatch, client):
    _base_settings(monkeypatch)
    captured: dict = {}

    def _completion(**kwargs):
        captured.update(kwargs)
        return {"choices": [{"message": {"content": "json-response"}}]}

    provider = LiteLLMProvider(
        agent_type="evaluator",
        model_override="anthropic/claude-opus-4-6",
        completion_fn=_completion,
        available_models=set(SUPPORTED_MODEL_IDS),
    )

    provider.evaluate_structured(
        "Score this candidate response holistically.",
        response_schema=_SCORE_SCHEMA,
        context=LLMCallContext(tenant_id="tenant_a", purpose="steps_cards"),
    )

    assert captured["model"] == "anthropic/claude-opus-4-6"
    assert captured["custom_llm_provider"] == "openai"
    assert "extra_body" not in captured
    assert "reasoning_effort" not in captured
    response_format = captured["response_format"]
    assert response_format["type"] == "json_schema"
    assert response_format["json_schema"]["strict"] is True
    assert response_format["json_schema"]["schema"]["additionalProperties"] is False


@pytest.mark.parametrize(
    ("model_id", "supports_reasoning_effort"),
    [
        ("gpt-5.3-codex", True),
        ("gemini/gemini-3.1-pro-preview", False),
        ("anthropic/claude-opus-4-6", False),
    ],
)
def test_reasoning_effort_payload_follows_declared_model_capability(
    monkeypatch,
    model_id: str,
    supports_reasoning_effort: bool,
) -> None:
    _base_settings(monkeypatch)
    captured: dict = {}

    def _completion(**kwargs):
        captured.update(kwargs)
        return {"choices": [{"message": {"content": "ok"}}]}

    provider = LiteLLMProvider(
        agent_type="codesign",
        model_override=model_id,
        reasoning_effort="high",
        completion_fn=_completion,
        available_models=set(SUPPORTED_MODEL_IDS),
    )
    provider.generate_variant("Generate", context=EXCLUDED_SIM_LLM_CALL_CONTEXT)

    sent_effort = captured.get("extra_body", {}).get("reasoning_effort")
    assert (sent_effort == "high") is supports_reasoning_effort
    assert "reasoning_effort" not in captured


@pytest.mark.parametrize("model_id", ("gemini/gemini-3.7-flash", "anthropic/claude-opus-4-6"))
def test_xhigh_support_follows_declared_model_capability(monkeypatch, model_id: str) -> None:
    _base_settings(monkeypatch)

    with pytest.raises(RuntimeError, match="^provider_reasoning_effort_not_supported$"):
        LiteLLMProvider(
            agent_type="codesign",
            model_override=model_id,
            reasoning_effort="xhigh",
            completion_fn=lambda **kwargs: kwargs,
            available_models=set(SUPPORTED_MODEL_IDS),
        )


@pytest.mark.parametrize("model_id", ("gpt-5.3-codex", "gemini/gemini-3.7-flash"))
def test_thinking_budget_support_follows_declared_model_capability(monkeypatch, model_id: str) -> None:
    _base_settings(monkeypatch)

    with pytest.raises(RuntimeError, match="^provider_thinking_budget_not_supported$"):
        LiteLLMProvider(
            agent_type="codesign",
            model_override=model_id,
            thinking_budget_tokens=1024,
            completion_fn=lambda **kwargs: kwargs,
            available_models=set(SUPPORTED_MODEL_IDS),
        )


def test_chatgpt_52_xhigh_uses_extra_body_pass_through(monkeypatch):
    _base_settings(monkeypatch)
    captured: dict = {}

    def _completion(**kwargs):
        captured.update(kwargs)
        return {"choices": [{"message": {"content": "ok"}}]}

    provider = LiteLLMProvider(
        agent_type="assistant",
        model_override="chatgpt/gpt-5.2",
        reasoning_effort="xhigh",
        completion_fn=_completion,
        available_models={"openai.gpt-5.2"},
        resolved_models_by_supported={"chatgpt/gpt-5.2": "openai.gpt-5.2"},
    )

    provider.contextual_hint("Hint", context=EXCLUDED_SIM_LLM_CALL_CONTEXT)

    assert captured["model"] == "openai.gpt-5.2"
    assert captured["extra_body"] == {"reasoning_effort": "xhigh"}
    assert "reasoning_effort" not in captured


def test_litellm_provider_persists_a4_replay_fields(monkeypatch, client):
    """WS10 A4: the provider records the replay fields on every scoring call —
    a 64-hex request_fingerprint, normalized request_params, the owning
    score_run_id + dimension (from context), and a per-run call_ordinal that is
    contiguous across the run (0 then 1)."""
    _base_settings(monkeypatch)

    def _completion(**kwargs):
        return {
            "id": "resp_a4",
            "model": kwargs["model"],
            "choices": [{"message": {"content": '{"key":"data_hygiene","score":4}'}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
        }

    provider = LiteLLMProvider(
        agent_type="evaluator",
        model_override="anthropic/claude-opus-4-6",
        completion_fn=_completion,
        available_models={"bedrock/global.anthropic.claude-opus-4-6-v1"},
        resolved_models_by_supported={
            "anthropic/claude-opus-4-6": "bedrock/global.anthropic.claude-opus-4-6-v1"
        },
    )
    session_id = uuid4()
    ensure_session(session_id, tenant_id="tenant_a", status="submitted")
    score_run_id = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=RubricProvenance(
            rubric_record_id="r1",
            version="1.0",
            owner_tenant_id=None,
        ),
        status="running",
        is_current=False,
        mode="live",
    )["id"]
    context = LLMCallContext(
        tenant_id="tenant_a",
        purpose="steps_cards",
        session_id=str(session_id),
        job_id="job-a4-fields",
        score_run_id=score_run_id,
        dimension="data_hygiene",
    )

    provider.evaluate_structured("score data_hygiene", response_schema=_SCORE_SCHEMA, context=context)
    provider.evaluate_structured("score communication", response_schema=_SCORE_SCHEMA, context=context)

    with SessionLocal() as db:
        records = (
            db.execute(
                select(LLMCallRecordModel)
                .where(LLMCallRecordModel.score_run_id == score_run_id)
                .order_by(LLMCallRecordModel.call_ordinal.asc())
            )
            .scalars()
            .all()
        )

    assert len(records) == 2
    for record in records:
        assert isinstance(record.request_fingerprint, str) and len(record.request_fingerprint) == 64
        assert isinstance(record.request_params, dict)
        assert record.score_run_id == score_run_id
        assert record.dimension == "data_hygiene"
    assert [record.call_ordinal for record in records] == [0, 1]
    # Distinct prompts -> distinct fingerprints (the replay key is prompt-sensitive).
    assert records[0].request_fingerprint != records[1].request_fingerprint


def _evaluator_capture_provider(monkeypatch):
    captured: dict = {}

    def _completion(**kwargs):
        captured.update(kwargs)
        return {"choices": [{"message": {"content": "{}"}}]}

    provider = LiteLLMProvider(
        agent_type="evaluator",
        completion_fn=_completion,
        available_models=set(SUPPORTED_MODEL_IDS),
    )
    return provider, captured


def test_workspace_turn_keeps_first_tool_call_and_logs_only_dropped_names(caplog):
    first = {
        "id": "call_first", "type": "function",
        "function": {"name": "patch", "arguments": json.dumps({"content": "private first draft"})},
    }
    second = {
        "id": "call_second", "type": "function",
        "function": {"name": "request", "arguments": "private discarded arguments"},
    }
    message = {"content": "private accompanying text", "tool_calls": [first]}
    response = {"choices": [{"message": message}]}
    caplog.set_level("WARNING", logger="aiw.llm")
    expected = _extract_workspace_turn_wire(response, allowed_tool_names=frozenset({"patch"}))
    assert caplog.records == []

    message["tool_calls"] = [first, second]
    assert _extract_workspace_turn_wire(response, allowed_tool_names=frozenset({"patch"})) == expected
    assert len(caplog.records) == 1
    warning = caplog.records[0]
    assert warning.levelname == "WARNING"
    assert json.loads(warning.getMessage()) == {
        "event": "workspace_turn_extra_tool_calls_dropped",
        "dropped_count": 1,
        "tool_names": ["request"],
    }
    assert "private" not in warning.getMessage()


def test_workspace_turn_rejects_non_list_tool_calls():
    response = {"choices": [{"message": {"content": "Draft text", "tool_calls": {"id": "call_invalid"}}}]}
    with pytest.raises(RuntimeError, match="^provider_litellm_workspace_tool_count_invalid$"):
        _extract_workspace_turn_wire(response, allowed_tool_names=frozenset({"patch"}))


def test_structured_effort_is_per_call_and_sampling_is_absent(client, monkeypatch):
    provider, captured = _evaluator_capture_provider(monkeypatch)
    schema = {'type': 'object', 'properties': {}, 'required': [], 'additionalProperties': False}
    for effort in ('low', 'medium'):
        captured.clear()
        provider.evaluate_structured('Classify the supplied evidence.', response_schema=schema,
                                     context=LLMCallContext(tenant_id="tenant_a", purpose="move_classifier"), reasoning_effort=effort)
        assert captured['extra_body'] == {'reasoning_effort': effort}
        assert not {'temperature', 'top_p', 'top_k', 'frequency_penalty', 'presence_penalty',
                    'candidate_count', 'thinking_budget'} & captured.keys()
    assert provider.reasoning_effort == 'medium'


def test_structured_system_and_user_message_roles(client, monkeypatch):
    provider, captured = _evaluator_capture_provider(monkeypatch)
    provider.evaluate_structured("evidence", response_schema={"type": "object", "properties": {}},
        context=LLMCallContext(tenant_id="tenant_a", purpose="feedback_assistant_chat"),
        system_message="rules", reasoning_effort="medium")
    assert captured["messages"] == [{"role": "system", "content": "rules"}, {"role": "user", "content": "evidence"}]
    assert not {"temperature", "seed", "top_p", "top_k"} & captured.keys()
